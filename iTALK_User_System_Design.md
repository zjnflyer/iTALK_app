# 即席（iTALK）用户系统与访问控制设计（`iTALK_User_System_Design.md`）

> **文档角色**：用户系统、认证授权、邀请制试用、游客模式与模型配额保护单一事实源（SSOT） | **最后更新**：`2027-01-01` | **状态**：`Stage 1 本地原型已实现（SQLite + Cookie 会话 + 9 宫格手势 + 20 席邀请制 + 游客试玩 + LLM 并发/预算护栏）；UX 迭代 v1.1：极简 landing、手势即验、2 次/60 秒登录锁（LOGIN_LOCKED）、ADMIN_JZ 固定 Z 手势 + ADMIN_TOKEN 二步验证；EdgeOne Makers + PostgreSQL + SES + COS/Blob 迁移「待实施」`  
> **关联文档**：[项目总览](./README.md) | [MVP 产品文档](./iTALK_MVP.md) | [技术架构文档](./iTALK_MVP_Tech_Architecture.md) | [界面设计规范](./design.md) | [道具与能量系统](./iTALK_Economy_Items_Energy_Design.md) | [变更日志](./CHANGELOG.md)  
> **代码对应**：`prototype-py/app/auth.py`（账号/手势/OTP/会话/席位/游客/登录守卫/管理员 ADMIN_JZ + ADMIN_TOKEN 二步）、`prototype-py/app/llm_guard.py`（attempt/并发槽/日预算/每用户日上限）、`prototype-py/app/mailer.py`（验证码投递）、`prototype-py/app/errors.py`（`ApiError`）、`prototype-py/app/main.py`（路由与鉴权依赖）、`prototype-py/app/db.py`（表结构与原子写入）、`prototype-py/scripts/local_admin.py`（本地 ADMIN_JZ 辅助脚本：`status|seed|reset-gesture|reset-guest`）。

---

## 1. 目标、范围与设计原则

iTALK 的 3 分钟闭环依赖真实 LLM 调用（OMNI / TEXT），在“每天 3 分钟的 AI 即兴表达健身房”定位下，第一轮小范围验证需要同时解决四件事：**让真实用户能被邀请进来、让账号不被批量抢注、让没账号的人能先试一次、让模型账单与并发不失控**。本文件定义这套用户系统在 Stage 1 本地原型（SQLite）中的完整行为；EdgeOne Makers / PostgreSQL 迁移见第 15 节（待实施）。

设计原则：

1. **无文字密码**：普通账号只认“邮箱 + 9 宫格手势”；本地管理员账号为 `ADMIN_JZ` + 固定 Z 字形手势，并在手势通过后追加 **`ADMIN_TOKEN` 二步验证**。验证码只用于注册与普通用户的忘记手势，不承担日常登录。
2. **封闭试用、公开邀请码**：20 个试用席位先到先得；邀请码由管理员在 `/admin` 生成/轮换/设过期，服务端只保存 HMAC 摘要，明文只在生成时返回一次。
3. **防抢注分层而不追求绝对**：邮箱规范化 + 一次性邮箱黑名单 + 设备 Cookie 唯一 + 同 IP 第二账号进入人工审核 + OTP 频控；对 CGNAT/校园网共用出口 IP 只“降级为待审核”，不硬封。
4. **游客零成本体验**：一次 3 分钟、零 LLM、零音频上传、零落库（仅设备/IP 反滥用计数），不占席位、不留练习数据；游客从 landing 直接进入，试玩结束「返回首页」回到 landing。
5. **每次模型调用都必须过闸**：`practice/start` 原子扣能量并签发一次性 attempt；warmup/practice 各只能消费一次；全局并发槽 + 每日预算 + 每用户日上限 + 频控四层兜底。
6. **单一实现、文档只写已实现行为**：本文件只描述当前代码真正落地的规则；尚未实现的路径明确标注「待实施」。
7. **极简登录体验（v1.1）**：未登录默认 landing 只保留品牌与「登录 / 注册 / 游客」三个按钮；登录页画完手势即自动验证（无登录按钮），可选「记住邮箱」；登录失败 2 次/60 秒锁定（`LOGIN_LOCKED`），取代旧 5 次/15 分钟与 `GESTURE_LOCKED`。

---

## 2. 角色矩阵与权限边界

| 角色 | 身份载体 | 可访问界面/页面 | 可调用接口 | AI / 算力 | 试用席位 | 数据 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **未登录访客** | 无账号；首次触达即被下发 `italk_device` Cookie（180 天） | **landing**（仅品牌 +「登录 / 注册 / 游客」三按钮）及其子页（登录、注册、找回手势、管理员验证）；`?invite=` 深链直达注册 | `GET /api/auth/session`、注册/登录/找回/登出、`POST /api/auth/admin/verify-token`、`GET /api/trial/status`、`GET /api/guest/status`、`GET /api/health`、`/api/guest/*` | 无（游客流程零 LLM） | 无 | 仅设备 Cookie、游客尝试记录、登录守卫、频控计数 |
| **游客** | `italk_device` Cookie 的 HMAC 设备哈希 | 游客 3 分钟试玩（30s 热身 + 90s 实战）+ 本地完整回放；结束「返回首页」回 landing | `/api/guest/start`、`/api/guest/complete`；**不调用** `/api/bootstrap`、`/api/practice/start`、`/api/*/analyze` | 零 LLM、零音频上传 | 不占席 | 仅 `guest_trials` 一行（设备哈希、IP 哈希、时间），不写 `profiles`/`practice_sessions`/切片 |
| **试用用户（`active`）** | `italk_session` Cookie → `auth_sessions` → `accounts`（`role='user'`） | 完整 3 分钟闭环、周复盘、我的、设置 | 第 11.2 节全部用户接口 | 受 attempt / 并发槽 / 日预算 / 每用户日上限约束 | 占用 1 席 | 练习记录、成就、经济、切片（`/api/clips/*` 仅本人可取） |
| **待审核用户（`pending_review`）** | 可正常登录并持有会话，但账号状态非 `active` | landing 登录后的「名额审核中」页 | **仅** `/api/auth/session`（查看状态）、`/api/auth/logout` | 不可调用 AI 与业务接口 | 暂时占 1 席（待审批/驳回/24h 超时释放） | 已建账号与 profile，尚无练习数据 |
| **ADMIN 管理员** | `italk_session` Cookie；`role='admin'`；本地 `username='ADMIN_JZ'`、邮箱 `admin@italk.local`；**固定 Z 字形手势 + `ADMIN_TOKEN` 二步验证** | landing 登录页 → 管理员验证（ADMIN_TOKEN）→ 应用闭环与 `/admin` 管理台 | 用户接口 + 第 11.3 节管理接口 | 同试用用户 | **不占席**、免邀请码 | 管理员账号 + 管理操作审计 |

**权限边界要点（按代码依赖 `_require_account` / `_require_active_account` / `_require_active_user_id` / `_require_admin`）：**

- 未登录访问任一“活动账号”接口 → `401 AUTH_REQUIRED`（`{"detail":"请先登录。","code":"AUTH_REQUIRED"}`）。
- `pending_review` 访问业务接口 → `403 PENDING_REVIEW`；`disabled` 账号的会话在查询时即失效（`auth_sessions` 关联校验 `accounts.status != 'disabled'`），登录直接 `403 ACCOUNT_DISABLED`。
- 非 ADMIN 访问 `/api/admin/*` → `403 ADMIN_REQUIRED`。
- 只有**本地测试模式**（`ITALK_ALLOW_TEST_MODE=1` 且 `ITALK_ENV != production`）下，请求头 `X-iTALK-User-Id: test-sandbox-user` 可映射为隔离沙盒账号（`role=user`，可访问用户接口与测试接口，**不可**访问管理接口）；该模式默认关闭（见第 13 节）。
- `/admin` 页面 HTML 本身公开展示静态壳，但管理 API 全部要求管理员会话；页面由前端再根据 `GET /api/auth/session` 的 `is_admin` 决定是否可操作。
- `/test` 测试入口与 `/api/test/*` 另受测试模式开关约束；生产（`ITALK_ENV=production`）强制关闭。
- **本地沙盒免登录（`ITALK_LOCAL_AUTO_LOGIN=1`，仅本地 SQLite）**：在本地 `.env` 显式设置该开关后，无需会话 Cookie 即自动以 `test-sandbox-user` 身份解析请求（`GET /api/auth/session` 返回 `authenticated:true / is_sandbox:true / local_auto_login:true`，`GET /api/bootstrap` 直接 200），前端启动不再显示 landing/登录门，直达主界面；不创建 `accounts` 行、不占席位、不签发会话 Cookie，仍受并发槽/每日预算约束，`/api/admin/*` 仍 `403 ADMIN_REQUIRED`。显式 `POST /api/auth/logout` 会写入浏览器会话级 `italk_sandbox_optout` 标记：此后回调 landing（`local_auto_login_suppressed:true`、业务接口回 401），landing 显示「进入本地沙盒」按钮（`POST /api/auth/local-auto-login` 清除标记并回到主界面），关闭标签页/新会话后再次免登录进入。**四层护栏**：`ITALK_ENV=production`、`ITALK_ALLOW_TEST_MODE=0`、PostgreSQL 后端（`ITALK_DB_BACKEND=pg` 或 EdgeOne PG 环境）任一命中即强制无效，因此任何线上部署（EdgeOne + PG + production）都不可能启用；`ITALK_LOCAL_AUTO_LOGIN` 默认 `0`。
- **本地沙盒管理员（`ITALK_LOCAL_SANDBOX_ADMIN=1`，仅本地 SQLite）**：虚拟沙盒账号 `test-sandbox-user` 直接具备 `role=admin`（`flags.local_sandbox_admin=true`），`GET /api/auth/session` 返回 `is_admin:true / account.role:'admin'`，`/api/admin/*` 全部可用，`/admin` 可直接打开；同样**不写 `accounts`、不占 20 席**，账号列表里不会出现沙盒，管理台仍只列出真实 `accounts` 行（本地默认仅有 `ADMIN_JZ`）。`POST /api/auth/local-auto-login` 重入时同样返回 `is_admin:true`。护栏与免登录完全相同：`ITALK_ENV=production`、`ITALK_ALLOW_TEST_MODE=0`、PG 后端任一命中即强制退回 `role=user`；默认 `0`。原有 `ADMIN_JZ` + 固定 Z 手势 + `ADMIN_TOKEN` 二步登录链路不变，可继续用于验证真实管理员流程。
- **兼容字段与已移除流程**：`admin_setup_available` 仍在 `GET /api/auth/session` 与登录成功响应中返回，但**恒为 `false`**；旧 `POST /api/auth/admin/first-gesture` 已删除（实测 404）；管理员不再有“首次设置手势”流程，也不能通过邮箱 OTP 重置手势。管理员登录为「`ADMIN_JZ` + 固定 Z 手势 → `ADMIN_TOKEN` 二步」。

---

## 3. 20 席公开邀请码试用

### 3.1 席位模型

- `trial_seats` 在 `init_db()` 时**预置 `seat_no = 1..20`** 共 20 行；`seat_limit = 20`（代码常量 `SEAT_LIMIT`）。
- `account_id IS NULL` 表示空席；`account_id` 非空表示已占用。**“已占席位 = `trial_seats` 中 `account_id` 非空的行数”**，直接由数据库实时统计，不额外维护计数器。
- `pending_review` 账号**也占用席位**（注册事务内即占座），直到管理员批准（维持占席）、驳回（释放）或 24 小时超时（释放）。
- **名额不会自动到期**：没有“试用期 N 天后自动释放”的逻辑。仅以下操作释放席位：
  - 管理员**停用**（`disable`）或**驳回**（`reject`）账号；
  - `pending_review` 超过 24 小时（惰性清理，见 7.4）；
  - 重新启用时若已无空席，返回 `409 SEAT_FULL`。
- 占席顺序：在注册事务内按 `seat_no` 升序取第一个空席（`ORDER BY seat_no LIMIT 1`），不做随机分配。

### 3.2 邀请码生命周期（`trial_config` 单行表）

`trial_config` 固定 `id=1`，初始 `signup_open=0`、`invite_code_hash=NULL`、`invite_expires_at=NULL`——**全新数据库默认关闭注册**，必须由管理员在 `/admin` 生成邀请码后才开放。

| 操作 | API | 行为 |
| :--- | :--- | :--- |
| 生成/轮换邀请码 | `POST /api/admin/invite/rotate`，body 可选 `{"expires_in_days": N}` | 生成 `ITALK-` + `secrets.token_urlsafe(9)`；**只把 HMAC-SHA256 摘要写入 `invite_code_hash`**；`signup_open` 置 1；`expires_in_days` 为正整数则设置 `invite_expires_at = now + N 天`，省略/0 则不过期；**明文 `invite_code` 仅在本次响应返回一次**；旧码立即失效。 |
| 开关注册 / 调整过期 | `POST /api/admin/settings`，body `{"signup_open": bool?, "invite_expires_in_days": int?}` | `signup_open` 控制报名开关；`invite_expires_in_days > 0` 重设过期时间，`<= 0` 清除过期（永不过期）；不改邀请码摘要。 |
| 查询状态 | `GET /api/trial/status`、`GET /api/auth/session`（`trial` 字段）、`GET /api/admin/overview`（`trial`） | 返回 `seat_limit`、`seats_taken`、`seats_remaining`、`signup_open`（= 配置开关 **且** 有剩余席位）、`invite_expires_at`、`guest_available`。 |

- 邀请码校验发生在三个位置：注册验证码请求（`signup/request-code`）、注册提交（`signup/verify`，事务内再次校验）、以及要求“报名开放”。错误分别为 `403 SIGNUP_CLOSED`、`403 INVITE_INVALID`、`403 INVITE_EXPIRED`。
- 邀请码本身**不绑定邮箱、不限制使用次数**；防抢注靠邮箱唯一、设备唯一、同 IP 审核、OTP 频控与 20 席总量共同约束。
- 邀请码明文只存在于管理员生成时的响应与管理员自己的保管处；数据库仅存摘要（HMAC 密钥来自 `ITALK_SECRET_KEY`，见 7.6）。轮换会覆盖旧摘要，旧码立即无效。

---

## 4. 注册流程：邀请码 + 邮箱验证码 + 两次一致的手势

### 4.1 端到端步骤

```text
1. landing →「注册」（或 `?invite=` 深链直达注册页；`?invite=` 会自动预填邀请码）
2. 填 邮箱 + 邀请码 → POST /api/auth/signup/request-code
      ├─ 校验邀请码、席位余量、邮箱格式/一次性域名、邮箱未被注册、设备未领取过
      ├─ 频控：同一规范化邮箱 5 次/小时、同一 IP 10 次/小时、60 秒重发冷却
      └─ 生成 6 位验证码（10 分钟有效、一次性、最多试 5 次）→ 开发环境 dev_code 回显 / 真实环境 SMTP 发送
3. 填 邮箱验证码 → 在 9 宫格手势盘连画两次，两次序列必须一致
4. POST /api/auth/signup/verify {email, invite_code, code, gesture}
      └─ 单事务：校验邀请码 → 校验并消费验证码 → 邮箱/设备唯一复核 → 抢占最低空席
                 → 同 IP 24h 判断 active / pending_review → 建 accounts + profile + 审计 → 提交
5. 响应 authenticated:true + account + trial + is_admin:false + admin_setup_available:false，种下 italk_session Cookie
   ├─ status=active → 进入正常 3 分钟闭环
   └─ status=pending_review → 前端展示“名额审核中”，业务接口 403 PENDING_REVIEW 直到管理员批准（退出重登仍回审核中页）
```

### 4.2 注册校验与错误

| 场景 | HTTP | `code` | 说明 |
| :--- | :--- | :--- | :--- |
| 报名未开放（默认初始状态/管理员关闭） | 403 | `SIGNUP_CLOSED` | `trial_config.signup_open=0` |
| 邀请码错误 | 403 | `INVITE_INVALID` | HMAC 比较（常量时间） |
| 邀请码过期 | 403 | `INVITE_EXPIRED` | `invite_expires_at <= now` |
| 20 席已满 | 409 | `SEAT_FULL` | 请求验证码与提交注册都会检查 |
| 邮箱格式非法/为空 | 400 | `EMAIL_INVALID` | 正则 + 长度 ≤ 254 |
| 临时/一次性邮箱域名 | 400 | `DISPOSABLE_EMAIL` | 见 7.1 黑名单 |
| 邮箱已注册 | 409 | `EMAIL_TAKEN` | 以规范化邮箱唯一键判断 |
| 设备已领取过试用名额 | 409 | `DEVICE_USED` | 同一 `italk_device` 哈希存在非停用账号 |
| 验证码错误 | 400 | `OTP_INVALID` | 失败一次 `attempts+1`，最多 5 次 |
| 验证码过期 | 400 | `OTP_EXPIRED` | 10 分钟 TTL |
| 验证码错误次数过多 | 400 | `OTP_TOO_MANY` | 需重新获取验证码 |
| 手势长度/重复点/格式问题 | 400 | `GESTURE_INVALID` | 见第 6 节 |
| 弱手势 | 400 | `GESTURE_WEAK` | 命中 12 个黑名单图案 |
| 请求过频/冷却中 | 429 | `RATE_LIMITED` | 响应带 `Retry-After` |
| 邮件服务未配置/发送失败 | 503 | `MAIL_UNAVAILABLE` / `MAIL_SEND_FAILED` | 本地 dev echo 开启时不走 SMTP |

- 注册提交的 IP 频控：`signup-verify:ip:{ip_hash}` 20 次 / 10 分钟。
- 验证码请求时先完成邀请码/席位/邮箱/设备校验，再发码；若邮箱已注册或设备已用过，**不会发送验证码**。
- 注册验证码请求的响应恒为 `{"ok": true, "resend_after_s": 60}`；只有 `ITALK_DEV_ECHO_OTP=1` 且 `ITALK_ALLOW_TEST_MODE=1` 时才额外包含 `dev_code`。
- 注册成功后 `profiles` 以账号 `id` 为主键自动初始化（默认 5 能量、5 紫水晶、1 盾牌等，与既有经济系统一致）。
- 当前**没有**“注册后必须邮箱验证激活”的独立状态：邮箱验证码在注册提交时即校验；账号状态仅由 `active` / `pending_review` / `disabled` 三态构成。

---

## 5. 登录、会话、忘记手势与登出

### 5.1 登录（`POST /api/auth/login`）

- **账号标识 `identifier`**：邮箱（先经邮箱规范化再按 `email_canonical` 匹配）或用户名（大小写不敏感；本地默认只有 `ADMIN_JZ` 拥有用户名）。管理员邮箱 `admin@italk.local` 在 API 层同样可匹配；自 UI `v3.7` 起，登录界面标签/占位/校验文案及管理台拒绝提示**不再外显 `ADMIN_JZ`**，但前端仍静默保留 `ADMIN_JZ` 大小写不敏感匹配。
- **凭证**：9 宫格手势序列（`gesture`，接受数组或数字字符串，如 `[1,5,9,6]` / `"1596"`）。**普通账号无文字密码**；本地管理员在正确手势后还需 `ADMIN_TOKEN` 二步（见 5.5）。
- **登录守卫（`login_guards`，2 次 / 60 秒）**：
  - 守卫键：已知账号 `acct:<account_id>`；未知标识 `ident:<HMAC(identifier)>`（identifier 去空白小写后 HMAC）。**未知邮箱同样按 2 次 / 60 秒锁定**。
  - 第 1 次失败 → `401 LOGIN_FAILED`（`账号或手势不正确。`）；第 2 次失败 → 写入 `locked_until = now + 60s`，返回 `429 LOGIN_LOCKED` + `Retry-After`（约 60 秒）。
  - 锁定期内该守卫键的**任何**登录/验证尝试（即使手势或 token 正确）都会先返回 `429 LOGIN_LOCKED`；60 秒后守卫自动过期，下一次失败重新从 1 开始计数。
  - 管理员的手势与 `ADMIN_TOKEN` 失败**共用** `acct:<admin_id>` 守卫（手势失败 1 次 + token 失败 1 次 → 第 2 次即锁）。
  - 成功登录（普通账号）、邮箱验证码重置成功、管理员二步验证成功均清空对应守卫。
  - 旧 `5 次 / 15 分钟` 与 `GESTURE_LOCKED` 已废止；旧 `gesture-fail:{id}` 桶仅在重置时做兼容清理。
  - 同一 IP 登录尝试共享 **30 次 / 15 分钟**桶（`login-ip`，辅助限流，`RATE_LIMITED`）；未知账号也会先 `bump` 该桶，但该路径直接 401/守卫锁，`RATE_LIMITED` 在后续命中已有账号的登录请求上判定。
  - `disabled` 账号 → `403 ACCOUNT_DISABLED`；`pending_review` 账号**允许登录**（以便看到审核状态、等待批准），但业务接口返回 `403 PENDING_REVIEW`。
- **普通账号成功响应**：`{"ok": true, "authenticated": true, "account": {...}, "trial": {...}, "is_admin": false, "admin_setup_available": false}`，并种下 `italk_session` Cookie。
- **管理员第一步（正确手势）**：返回 `200 {"ok": true, "requires_admin_token": true, "admin_challenge": "...", "identifier": "ADMIN_JZ"}`；**不创建会话、不设置 `italk_session` Cookie**（若请求未带设备 Cookie，仍可能下发 `italk_device`），需继续调用 `POST /api/auth/admin/verify-token`（见 5.5）。`ADMIN_TOKEN` 未配置时正确手势也直接返回 `503 ADMIN_TOKEN_UNCONFIGURED`。
- **前端登录页（v1.1 / UI v3.7）**：landing 升级为竖屏手机等高三段式布局（底部按钮、中部呼吸声波极简动效），各子页采用单行顶栏并将返回按钮置于右上角；登录页画完（≥4 点）即自动提交 `POST /api/auth/login`（**无登录按钮**）；空值或非法邮箱时本地提示「请输入邮箱地址 / 请输入正确的邮箱地址」、不发请求（`ADMIN_JZ` 仅静默放行，不外显于界面）；第 1 次失败重置手势可重画，第 2 次失败按 `Retry-After` 启动 60 秒倒计时并禁用输入/手势盘，倒计时结束自动恢复；「记住邮箱」仅在勾选且成功登录后写 `localStorage('italk_last_identifier')`，取消勾选清除，**不记 `ADMIN_JZ`**；**注册/找回手势成功仍会保存邮箱**（不受登录页 checkbox 影响）；详见 [design.md](./design.md) 3.1。

### 5.2 会话与 Cookie

| 项 | 实现 |
| :--- | :--- |
| 会话 Cookie | `italk_session`；值为 `secrets.token_urlsafe(32)` 随机串；`HttpOnly`、`SameSite=Lax`、`Path=/`；默认 `max_age = ITALK_SESSION_TTL_DAYS × 86400`（默认 30 天）；`Secure` 由 `ITALK_COOKIE_SECURE` 显式决定，未设置时当 `ITALK_PUBLIC_ORIGIN` 以 `https://` 开头则置 `Secure`；**`ITALK_ENV=production` 时无条件 `Secure`**（设备 Cookie 同样适用） |
| 会话落库 | `auth_sessions`：`token_hash = SHA-256(token)` 为主键；`account_id`、`created_at`、`expires_at`、`revoked_at`、`ip_hash`、`last_seen_at`；**不保存明文 token** |
| 设备 Cookie | `italk_device`；180 天；`HttpOnly`、`SameSite=Lax`；值 24 字节随机 token；服务端只保存/比较 HMAC 设备哈希；首次访问任何 auth/guest 接口即下发（`GET /api/auth/session` 也会下发） |
| 会话校验 | 每次请求按 `token_hash` 查 `auth_sessions`，要求 `revoked_at IS NULL`、`expires_at > now`、关联账号 `status != 'disabled'`；`pending_review` 可通过会话校验但会被业务依赖拦截 |
| 撤销 | 登出撤销当前会话；忘记手势重置撤销该账号**全部**会话（管理员账号不支持 OTP 重置）；管理员 `revoke-sessions` 撤销全部会话；`disable` / `reject` 亦撤销全部会话；`disabled` 账号的旧会话直接失效 |
| 会话清理 | 过期/撤销行保留在表中，无后台清理任务（见 17 节）；未实现“记住我/多设备列表/会话滑动续期”（`expires_at` 自创建起固定，`last_seen_at` 仅创建时写入）；「记住邮箱」只影响登录页账号预填，不延长会话 |

### 5.3 忘记手势（邮箱验证码 + 重设手势）

```text
1. landing →「登录」→「忘记手势？」→ 输入邮箱 → POST /api/auth/login/request-code {email}
      ├─ 频控：IP 10 次/小时、邮箱 5 次/小时、60 秒冷却
      ├─ 无论邮箱是否存在都返回 {"ok": true, "resend_after_s": 60}（不暴露账号存在性）
      └─ 仅当账号存在、非 disabled 且 role != 'admin' 时生成 reset 验证码并发送；dev echo 开启时响应带 dev_code
2. 输入验证码 + 重新连画两次一致的新手势 → POST /api/auth/login/verify-code {email, code, gesture}
      ├─ 单事务：消费验证码 → 更新 gesture_hash/gesture_salt/gesture_updated_at
      │           → 撤销该账号全部 auth_sessions → 写 audit(gesture_reset)
      └─ 成功后清空该账号登录守卫并自动登录：种新会话 Cookie，返回 authenticated:true + account + trial
3. 旧会话全部失效（其他设备被登出）；旧手势作废，新 salt 重新生成
```

- 重置验证码同样 6 位、10 分钟有效、一次性、最多 5 次尝试；`reset-verify` IP 限 15 次 / 10 分钟。
- 未知邮箱、`disabled` 账号**或管理员账号**在提交阶段统一返回 `400 OTP_INVALID`（`邮箱或验证码不正确，请重新获取验证码。`），不泄露账号状态；该路径仍会尝试消费一次验证码尝试次数。
- **管理员账号禁止邮箱 OTP 重置手势**：`request-login-code` 对 admin 不发码（仍返回统一的 `{ok:true, resend_after_s:60}`、无 `dev_code`）；`reset_gesture_via_code` 对 admin 不修改手势、统一 `400 OTP_INVALID`。管理员手势固定为 Z，只能通过本地脚本重写。
- 普通账号重置成功会清空 `acct:<id>` 登录守卫（解除 2 次/60 秒锁定）；同时保留对旧 `gesture-fail:{id}` 桶的兼容清理。
- 新验证码签发时会把该邮箱同用途的旧未消费验证码标记为已消费（旧码作废）。

### 5.4 登出

`POST /api/auth/logout`：将当前 `italk_session` 对应行置 `revoked_at`，并清除 Cookie；幂等，未登录调用亦返回 `{"ok": true}`。前端退出后回到 landing（不再渲染旧登录门）；会话过期/业务 401 同样回 landing。

### 5.5 本地 ADMIN_JZ、固定 Z 手势与 ADMIN_TOKEN 二步验证

- **本地 seed / 迁移**：`.env` 设 `ITALK_LOCAL_ADMIN_BOOTSTRAP=1` 时，应用启动 `lifespan` 调用 `ensure_local_admin()`：
  - 不存在管理员 → 创建 `accounts`：`username='ADMIN_JZ'`、`email='admin@italk.local'`、`role='admin'`、`status='active'`、**不占席**、`flags.local_admin`；自动建 profile；审计 `local_admin_bootstrap`。
  - 存在旧 `username='ADMIN'` 的 admin → **就地迁移**为 `ADMIN_JZ`（保留账号 id 与数据），审计 `local_admin_migrated`；旧 `ADMIN` 不再可登录。
  - 已存在 `ADMIN_JZ` → 每次启动都会**重写其固定 Z 手势 hash/salt**，审计 `local_admin_gesture_refresh`（确保 Z 始终有效）。
  - **固定 Z 手势** = `[1, 2, 3, 5, 7, 8, 9]`（按点阵 1-2-3-5-7-8-9 连成 Z，7 个不重复点；满足 4–9 长度且不在弱图案黑名单）。管理员手势**不能从界面修改**，也不能用邮箱 OTP 重置；`scripts/local_admin.py reset-gesture` 即重新写入该固定 Z。
- **二步验证流程（`ADMIN_TOKEN`）**：
  1. `POST /api/auth/login` 以 `ADMIN_JZ` + Z 手势 → 返回 `200 {"ok":true, "requires_admin_token":true, "admin_challenge":"...", "identifier":"ADMIN_JZ"}`；不建会话、不设会话 Cookie；写审计 `admin_2fa_challenge`。
  2. `POST /api/auth/admin/verify-token {challenge, token}` → 成功则清守卫、更新 `last_login_at`、写审计 `admin_2fa_success`，返回普通登录成功响应（`is_admin:true`、`admin_setup_available:false`）并种下 `italk_session` Cookie。
  - `admin_challenge`：HMAC 签名的临时凭证，负载为 `account_id|exp|nonce` 的 base64url + `.` + HMAC-SHA256 hex；**TTL 300 秒（5 分钟）**；过期或被篡改 → `400 ADMIN_CHALLENGE_INVALID`（提示重新登录）。
  - token 错误 → 审计 `admin_token_fail`；第 1 次 `401 ADMIN_TOKEN_INVALID`，第 2 次（与手势共用同一 `acct:<admin_id>` 守卫）`429 LOGIN_LOCKED` + `Retry-After`；锁定期内正确 token 也 429。
  - `ADMIN_TOKEN` 未配置 → `503 ADMIN_TOKEN_UNCONFIGURED`（登录第一步正确手势时也直接 503，不签发 challenge）；普通用户登录不受影响。
  - challenge 对应的管理员不存在/非 active → `403 ACCOUNT_DISABLED`。
- **`ADMIN_TOKEN` 配置**：env `ADMIN_TOKEN`（兼容 `ITALK_ADMIN_TOKEN`；`.env.example` 有占位，本地实际值只写在本机 `.env`，**文档不记录**）。服务端用 `hmac.compare_digest` 比较；token 仅在后端读取，不出现在 API 响应或前端代码中（前端仅提交用户输入）。
- **旧流程已移除**：`POST /api/auth/admin/first-gesture` 路由已删除（实测 404）；`admin_setup_available` 兼容字段仍在 session 与登录成功响应中返回但**恒为 `false`**；旧「ADMIN 首次设置手势」引导卡/视图/前后端逻辑全部删除。
- **辅助脚本**（`prototype-py/scripts/local_admin.py`，在 `prototype-py/` 下运行）：
  - `status`：显示 ADMIN_JZ 是否存在/角色/固定 Z 是否已设，以及 `ADMIN_TOKEN` 已配置/未配置（**不打印值**）。
  - `seed`：确保 ADMIN_JZ 存在并写入固定 Z。
  - `reset-gesture`：把 ADMIN_JZ 手势重新写为固定 Z（**不是清空**；不存在首次设置流程）。
  - `reset-guest`：清空本地 `guest_trials` 与 `guest-ip:*` 频控桶，用于重测游客试玩。
- **安全注意**：Z 字形是公开的固定手势，本地管理员登录安全依赖 `ADMIN_TOKEN`；本地 `.env` 的 token 仅用于开发，生产必须换长随机值并关闭 `ITALK_LOCAL_ADMIN_BOOTSTRAP`。
- **生产管理员**：`ITALK_ENV=production` 时本地 seed/ADMIN_JZ 后门强制关闭。规划中的“`ITALK_ADMIN_EMAIL` 邮箱验证码开通/登录”**尚未实现**，列为待实施（第 15 节）。

---

## 6. 9 宫格手势规范

### 6.1 点阵与序列

```text
 1   2   3
 4   5   6
 7   8   9
```

- 序列为 1..9 的点号；**长度 4–9 个点，且不得重复**（重复点会被后端 `GESTURE_INVALID` 拒绝）。
- 弱图案黑名单（12 个，命中即 `GESTURE_WEAK`）：`1234`、`4321`、`1478`、`8741`、`7894`、`4987`、`12369`、`96321`、`14789`、`98741`、`13579`、`97531`（覆盖首行/首列/末行/末列/对角线的 4 点直线与常见“Z/蛇形”图案）。
- 注册与忘记手势重置都执行同一套校验与弱图案拒绝；登录时密码学校验失败不区分“账号不存在/手势错误”，按登录守卫处理（第 1 次 `401 LOGIN_FAILED`，第 2 次 `429 LOGIN_LOCKED`；不会因为重绘弱图案而提示“弱手势”）。
- **管理员固定 Z 手势**：`[1, 2, 3, 5, 7, 8, 9]`（点阵 1-2-3-5-7-8-9，7 个不重复点），由本地 bootstrap 每次启动重写；不在弱图案黑名单内。管理员登录画一次 Z，然后进入 `ADMIN_TOKEN` 二步验证（第 5.5 节）。
- **前端手势盘**：注册与忘记手势重置要求连续两次绘制一致后才提交；登录只画一次，**画完（≥4 点）即自动提交**（无登录按钮）；管理员同样画一次 Z 后进入 token 页。前端交互、键盘可达与“两次不一致”的提示规范见 [design.md](./design.md) 第 3.2 节。
- **后端只接受最终点序列**：是否由前端在滑动经过未访问中间点时自动补入中间点，属于前端手势盘交互（见 [design.md](./design.md)）；后端对收到的序列按“4–9 个不重复点 + 弱图案黑名单”校验。`gesture` 也可传数字字符串（如 `"1596"`），后端会提取其中 `1–9` 的数字。

### 6.2 存储与校验

- 算法：**PBKDF2-HMAC-SHA256，200,000 次迭代**。
- 输入：手势数字串（ASCII）+ **每账号随机 16 字节 salt** + **`ITALK_GESTURE_PEPPER`**（未设置时回退到 `ITALK_SECRET_KEY`，再回退到本地开发默认串）。
- 落库：`accounts.gesture_hash`（十六进制摘要）与 `accounts.gesture_salt`（十六进制 salt）；`gesture_updated_at` 记录设置/重置时间。
- 校验：重新计算后 `hmac.compare_digest` 常量时间比较。
- 重置手势会重新生成 salt；**原文手势、两次绘制序列、前端轨迹点均不写入数据库、日志或审计事件**。
- 防暴力：**每账号（或未知标识）2 次失败 / 60 秒锁定** + IP 登录桶 30 次/15 分钟；锁定期内即便手势正确也先返回 `429 LOGIN_LOCKED`；管理员手势与 `ADMIN_TOKEN` 失败共用同一守卫（见 5.1、7.5）。
- 已知边界：手势空间远小于强密码（4–9 点不重复序列约 60 万种量级，且受弱图案限制）；普通用户依赖服务端 200k 次 PBKDF2 + per-account salt + pepper + 2 次/60 秒登录锁，未引入设备绑定 MFA；本地管理员额外有公开固定 Z + `ADMIN_TOKEN` 二步（安全实际依赖 token 强度与保管）。

---

## 7. 防抢注与账号治理

### 7.1 邮箱规范化与一次性邮箱

`canonicalize_email(raw)` 返回 `(clean_email, email_canonical)`：

1. 去首尾空白并**全部小写**；拒绝空值、长度 > 254、不匹配 `^[^\s@]+@[^\s@]+\.[^\s@]+$` 的输入（`EMAIL_INVALID`）。
2. 域名去首尾 `.`，若命中**一次性/临时邮箱域名黑名单**（当前 26 个，如 `mailinator.com`、`10minutemail.com`、`yopmail.com`、`guerrillamail.com`、`temp-mail.org` 等，完整列表见 `auth.DISPOSABLE_EMAIL_DOMAINS`）→ `DISPOSABLE_EMAIL`。
3. **去 `+tag`**：本地部分在第一个 `+` 处截断（适用于所有域名）。
4. **Gmail 去点**：域名是 `gmail.com` 或 `googlemail.com` 时移除本地部分全部 `.`。
5. 以 `local@domain` 作为唯一键 `email_canonical` 落库；`email` 保存清理后的小写原始邮箱。

边界（如实记录）：`googlemail.com` 与 `gmail.com` 不做域名合并；`+tag` 剥离对所有域名生效；不校验邮箱真实可达性（验证码环节间接验证）；一次性域名黑名单是有限集合，不覆盖所有临时邮箱服务。

### 7.2 唯一性约束（数据库层兜底）

- `accounts.email_canonical UNIQUE`：同一规范邮箱只能注册一次。
- `accounts.username UNIQUE`：用户名（本地仅 `ADMIN_JZ` 使用；旧 `ADMIN` 启动时就地迁移为 `ADMIN_JZ`）。
- **部分唯一索引**：`CREATE UNIQUE INDEX idx_accounts_device_active ON accounts(signup_device_hash) WHERE signup_device_hash IS NOT NULL AND status != 'disabled'`——同一设备哈希只能对应 **1 个非停用账号**。
- 并发注册时，事务内先查再插，唯一索引作为第二道防线；`IntegrityError` 映射为 `EMAIL_TAKEN` / `DEVICE_USED`。

### 7.3 设备 Cookie 与“同设备 1 个非停用账号”

- 设备标识是服务端下发的 `italk_device` HttpOnly Cookie（180 天），其值经 HMAC 后得到 `signup_device_hash`。
- 注册请求验证码时与提交注册时都会检查：若该设备哈希已关联任何 **非 `disabled`** 账号 → `409 DEVICE_USED`。
- 管理员停用/驳回后该设备不再被占用（唯一索引只约束非停用账号）；该设备再次注册时允许成功，新账号会在 `flags` 中记录 `device_reused_history = true` 供审计。
- 设备 Cookie 只是**软绑定**：清 Cookie / 换浏览器/profile 会得到新设备标识；因此还要配合 IP 审核、OTP 频控与 20 席总量，不把设备 Cookie 当作安全边界。
- 首个注册账号即使用于 ADMIN_JZ 登录的浏览器也不会占用设备哈希（本地 ADMIN_JZ 的 `signup_device_hash` 为 NULL）。

### 7.4 同 IP 24 小时第 2 个注册 → `pending_review`

- 注册事务内检查：是否存在 `signup_ip_hash` 相同、`created_at` 在最近 24 小时内、且 `status != 'disabled'` 的账号。
- 若存在：
  - 新账号 `flags.shared_ip = true`；
  - 当 `ITALK_REVIEW_ON_SHARED_IP=1`（默认）时，新账号状态置为 **`pending_review`**（仍占席），不直接拒绝；
  - 当 `ITALK_REVIEW_ON_SHARED_IP=0` 时，仅记录 `shared_ip` 标记，账号直接 `active`（用于明确信任共用网络的环境）。
- **为什么是待审核而不是硬封**：运营商 CGNAT、校园/公司/宿舍共用出口 IP 会让完全无关的用户共享同一公网 IP；硬封会误伤。代价是同一出口的正常新用户需要管理员点一次“通过”。
- 管理员在 `/admin` 的“待审核”中 `approve` → `active`（保持原席位）；`reject` → `disabled` + 释放席位 + 撤销会话。
- `pending_review` 超时：`PENDING_REVIEW_TTL_HOURS = 24`。**惰性清理**：在调用 `GET /api/trial/status`、`GET /api/guest/status`、`GET /api/auth/session`、`GET /api/admin/overview` 等会读取试用状态的路径时，先执行 `expire_stale_pending()`：超过 24 小时者置 `disabled`、释放其席位、撤销全部会话，并写 `audit_events(kind='pending_review_timeout')`。没有独立的后台定时任务。
- 注意：同 IP 判断只针对**注册**；登录不因共享 IP 被拦截（登录有自己的 IP 频控桶）。

### 7.5 频控与登录守卫（`rate_limits` + `login_guards`）

**登录守卫（`login_guards`，v1.1 新增；与 `rate_limits` 独立）**：`guard_key` 主键、`fail_count`、`locked_until`。

| 守卫键 | 失败阈值 / 锁定时长 | 说明 |
| :--- | :--- | :--- |
| `acct:<account_id>` | 2 次失败 → 锁 60 秒 | 已知账号（含 ADMIN_JZ）；**手势与 ADMIN_TOKEN 失败共用** |
| `ident:<HMAC(identifier)>` | 2 次失败 → 锁 60 秒 | 未知标识（未知邮箱等）；标识去空白小写后 HMAC，不落明文 |

- 第 1 次失败 → `401 LOGIN_FAILED`（或 token 的 `401 ADMIN_TOKEN_INVALID`）；第 2 次失败 → 写 `locked_until=now+60s` 并返回 `429 LOGIN_LOCKED` + `Retry-After`；锁定期内任何尝试（含正确手势/token）→ `429 LOGIN_LOCKED`；锁定过期后该行删除，下次失败重新计数。
- 成功登录（普通账号）、OTP 重置成功、管理员二步验证成功 → 删除对应 `login_guards` 行；`disable`/`reject` 不额外清守卫（账号已不可登录）。
- 旧 `gesture-fail` 桶不再作为锁定依据，仅在 OTP 重置时做兼容清理；旧 `5 次/15 分钟`、`GESTURE_LOCKED` 已废止。

**固定窗口桶（`rate_limits`）**：

| 桶 | 限值 | 说明 |
| :--- | :--- | :--- |
| `signup-otp:email:{canon}` | 5 次 / 小时 | 注册验证码请求 |
| `signup-otp:ip:{ip_hash}` | 10 次 / 小时 | 注册验证码请求 |
| `signup-cooldown:{canon}` | 60 秒 1 次 | 发送后冷却；冷却中返回 429 + `resend_after_s` |
| `signup-verify:ip:{ip_hash}` | 20 次 / 10 分钟 | 注册提交 |
| `reset-otp:ip:{ip_hash}` | 10 次 / 小时 | 重置验证码请求 |
| `reset-otp:email:{canon}` | 5 次 / 小时 | 重置验证码请求 |
| `reset-cooldown:{canon}` | 60 秒 1 次 | 发送后冷却 |
| `reset-verify:ip:{ip_hash}` | 15 次 / 10 分钟 | 重置提交 |
| `login-ip:{ip_hash}` | 30 次 / 15 分钟 | 登录尝试的 IP 辅助桶（含未知账号） |
| `guest-ip:{ip_hash}` | `ITALK_GUEST_MAX_PER_IP_DAY`（默认 5）次 / 24 小时 | 游客启动 |
| `analysis-day:{user_id}:{YYYY-MM-DD(Asia/Shanghai)}` | `ITALK_USER_DAILY_ANALYSES`（默认 8） | 每用户每日分析许可 |
| `weekly-refresh:{user_id}` | 1 次 / 10 分钟 | `GET /api/weekly-report?refresh=true` |

- 实现：`rate_limits(bucket PRIMARY KEY, window_start, count)`；固定窗口从 UTC 时间戳按窗口秒数对齐；超限抛 `429 RATE_LIMITED` 并带 `Retry-After`；登录守卫锁定为 `429 LOGIN_LOCKED`（同样带 `Retry-After`）。
- OTP 本身的防爆破：6 位数字、HMAC 落库、10 分钟、一次性、最多 5 次尝试（与发送频控独立计数）。
- 登录 IP 桶细节：未知账号的登录尝试会 `bump_rate(login-ip)` 后按登录守卫返回 `401 LOGIN_FAILED` / `429 LOGIN_LOCKED`，该次请求本身不判定 IP 桶的 `RATE_LIMITED`；后续命中已有账号的登录请求会先按 `login-ip` 桶 `enforce_rate`，超限才返回 `429 RATE_LIMITED`。这是现有实现的行为，记录备查。

### 7.6 审计与 IP 隐私

- **IP 只存 HMAC-SHA256 哈希**（密钥 `ITALK_IP_HASH_SECRET`，缺省回退到 `ITALK_SECRET_KEY`/`ITALK_GESTURE_PEPPER`）；客户端 IP 优先取请求头 `EO-Connecting-IP`（EdgeOne 边缘注入），否则取连接对端地址。
- 审计表 `audit_events(id, account_id, kind, ip_hash, meta, created_at)` 记录：`signup`、`pending_review_timeout`、`local_admin_bootstrap`、`local_admin_migrated`、`local_admin_gesture_refresh`、`admin_2fa_challenge`、`admin_2fa_success`、`admin_token_fail`、`gesture_reset`、`invite_rotate`、`trial_settings`、`admin_approve`、`admin_reject`、`admin_disable`、`admin_enable`。`meta` 为 JSON（如注册时记录 `status` 与 `seat_no`、管理员 seed/迁移记录 `username`/`gesture`）。旧 `admin_gesture_bootstrap` 已随首次设置流程移除。
- 审计事件**只写不读**：当前没有查询审计的 API（管理台不展示）；`audit_events` 不保存邮箱、手势、验证码或会话 token。
- 已知边界：本地直连时客户端可自行伪造 `EO-Connecting-IP`，从而影响 IP 频控/共享 IP 审核；线上必须由 EdgeOne 覆盖该请求头（见 17 节）。

### 7.7 管理员审批与停用回收

| 操作 | 前置状态 | 效果 |
| :--- | :--- | :--- |
| `approve` | `pending_review` | → `active`；保留席位；不解冻/不撤销会话 |
| `reject` | `pending_review` | → `disabled`；释放席位；撤销全部会话 |
| `disable` | 任意非 admin 账号 | → `disabled`；释放席位；撤销全部会话；重复调用幂等 |
| `enable` | `disabled` | → `active`；若已无席位则先补占最低空席，无空席返回 `409 SEAT_FULL`；已占席则直接启用 |
| `revoke-sessions` | 任意存在的账号 | 撤销该账号全部未撤销会话（不影响状态与席位） |

- `approve` / `reject` 要求账号当前处于 `pending_review`，否则 `400 NOT_PENDING`。
- 管理员账号不可被停用：`400 CANNOT_DISABLE_ADMIN`；对 ADMIN 调 `enable` 是幂等成功。
- 不存在“删除账号”接口；停用是逻辑删除，已产生的练习数据、切片与 profile 保留。
- 管理员可在 `/admin` 看到账号列表（邮箱、用户名、角色、状态、flags、席位、注册/最近登录时间）、20 席占用图、待审核数、今日用量与邀请码过期时间。

### 7.8 升级方案：手机号验证（预留，未实施）

- 当前只有邮箱验证码；中国大陆手机号短信验证尚未接入（无短信服务商、无手机号字段、无验证码模板）。
- 预留路径：后续可增加 `accounts.phone` / `phone_verified_at`，把注册与找回的 OTP 通道抽象为 `mailer` 同级的 `sms` 通道，并让同设备/同 IP 的待审核策略继续复用。**本轮未实现任何手机号相关逻辑**。

---

## 8. 游客试玩模式

### 8.1 产品规则

- 入口：landing 的「游客」按钮；点击后直接 `POST /api/guest/start` 并进入游客流程（无需账号、无需邀请码、不占 20 席）。设备已用过时，点击「游客」会在 landing 下方显示一行「本次游客试玩已使用，注册或登录后继续练习。」（不新增按钮/弹窗）；`guest/start` 返回 429 时也在该行提示。
- 时长：**一次 3 分钟**——30 秒热身 + 90 秒实战（`POST /api/guest/start` 返回 `warmup_seconds: 30`、`practice_seconds: 90`）。
- **零 LLM**：游客流程不调用 `/api/practice/start`、`/api/warmup/analyze`、`/api/practice/analyze`；没有评分、反馈、切片、微自省、能量/成就/周报。
- 90 秒实战结束后，前端用**浏览器本地 Blob 完整回放**刚才的录音；**音频不上传、不保存、仅驻留内存**，离开/刷新即释放。
- 体验结束后引导「注册」领取试用名额（`/api/auth/signup/request-code` 流程）或登录；结束页按钮为「注册」「返回首页」。
- 设备上只能试玩一次：`guest_trials` 以设备哈希为主键；**刷新/重进算已用**（`/api/guest/start` 时即落库）。清 Cookie/换浏览器可绕过，属于已知边界（见 17 节）。
- 游客试玩不写 `practice_sessions`、不创建 profile、不产生切片；仅在 `guest_trials` 留一行 `device_hash / ip_hash / created_at / completed_at`。**当前前端流程不调用 `POST /api/guest/complete`**，因此通过界面完成试玩时 `completed_at` 保持 `NULL`；“是否已用”只看该设备哈希是否存在行，与 `completed_at` 无关。该接口保留用于后续埋点/测试。
- 游客前端实现要点（`static/auth.js`）：自研 3 分钟试玩壳，复用现有 `startMicCapture/stopMicCapture` 采集 WAV Blob，**只**调用 `/api/guest/status` 与 `/api/guest/start`（不调用 `/api/bootstrap`、`/api/practice/start`、`/api/*/analyze` 或 `/api/guest/complete`）；热身阶段不录音，实战阶段录音（可提前结束，至少 5 秒；90 秒到点自动停止）；M10 突发词 / M19 插话在游客实战中仍会本地触发（M19 用浏览器 `speechSynthesis` 播报并暂停录音/倒计时）；结束后用 `URL.createObjectURL(blob)` 做 `<audio controls>` 完整回放，退出/`pagehide`/刷新时 `revokeObjectURL` 并清空内存 Blob。**音频不上传、不落盘、不生成切片。**

### 8.2 后端接口与限流

| 接口 | 说明 |
| :--- | :--- |
| `GET /api/guest/status` | `{available: bool, trial: {...}}`；`available` 取决于当前 `italk_device` 是否已有游客记录；`trial` 为试用状态（含 `guest_available`）。landing 的「游客」按钮始终展示；可用性未知时按钮保持可点（由 `POST /api/guest/start` 最终判定），已知已用/返回 409 时只在 landing 下方显示一行提示，不新增 CTA；`start` 返回 `429` 时同样在该行提示。 |
| `POST /api/guest/start` | 校验设备哈希存在 → 先 `guest-ip:{ip_hash}` 每日计数（默认 5 次/IP/24h，超限 `429 RATE_LIMITED`）→ `guest_trials` 已存在则 `409 GUEST_USED`，否则插入并提交 → 返回 `started`、`guest_trial_id`（设备哈希前 16 位）、`combo`（随机每日组合 `lang_pref="random"`）、`warmup_seconds: 30`、`practice_seconds: 90`、`notice`。 |
| `POST /api/guest/complete` | 幂等写入 `guest_trials.completed_at`（仅当为空）；返回 `{"ok": true}`。**接口存在，但当前前端未调用**（界面完成试玩不会写该字段，见 8.1）。 |

- 若请求没有设备 Cookie 且未带有效设备标识，`start` 返回 `400 DEVICE_MISSING`；但正常入口会先经 `GET /api/auth/session` 或 `/api/guest/status` 下发设备 Cookie。
- IP 限流按“启动请求次数”计数：同一设备重复点开始也会消耗 IP 配额（已用设备再次调用时先自增 IP 计数，再被 `GUEST_USED` 拦截，属实现细节）。
- 游客接口不要求登录、不经过 attempt/并发槽/日预算；它们本身不触发任何模型调用。
- 游客组合是随机的每日组合（`lang_pref="random"`），**不写入**当日组合覆盖表，也不影响任何账号的“换一换”次数。

---

## 9. 模型并发与预算保护

### 9.1 分层总览

```text
POST /api/auth/* 会话校验（活动账号）
   └─ POST /api/practice/start：原子扣 5 能量 + 建 attempt（TTL 15 分钟；全局未过期 attempt ≤ 8）
        └─ POST /api/warmup/analyze / api/practice/analyze（multipart 带 attempt_id）
             ├─ 1) claim attempt step：warmup/practice 各一次，practice 必须先完成 warmup
             ├─ 2) 全局并发槽 llm_slots（默认 2；最多等 20s → 429 LLM_BUSY + Retry-After: 10）
             ├─ 3) 每用户每日分析许可（默认 8 → 429 USER_DAILY_LIMIT）
             ├─ 4) 全局每日分析预算（默认 60，Asia/Shanghai；用尽 → 503 DAILY_BUDGET_EXHAUSTED）
             └─ 5) 真正调用模型（整个请求 100s 超时，见 9.6；超时 504 + 释放 claim/槽位）
   └─ GET /api/weekly-report?refresh=true：每用户 10 分钟 1 次（不经过并发槽/日预算，见 9.7）
```

### 9.2 attempt 机制（`practice_attempts`）

- `POST /api/practice/start` 现在返回 `{"started": true, "energy_spent": 5, "attempt_id": "...", "attempt_expires_at": "...", "profile": {...}, "shop_items": [...]}`。
- **每次开始（每次调用 `POST /api/practice/start`）签发一个 attempt，扣一次 5 能量**；一个 3 分钟闭环内的 warmup 与 practice 共用同一个 `attempt_id`。未过期的旧 attempt 仍计入全局活跃数（不因再次 start 而作废）；因此重复点击开始会重复扣能量并占用活跃额度。
  - 在 `BEGIN IMMEDIATE` 事务内：先对齐每日状态（能量跨日重置等），检查全局未过期 attempt 数量 ≥ `ITALK_MAX_ACTIVE_ATTEMPTS`（默认 8）→ `409 ATTEMPT_BUSY`（`Retry-After: 10`）；检查能量 ≥ 5 → 不足 `409 ENERGY_INSUFFICIENT`；扣除 5 能量并插入 `practice_attempts`，一起提交。任何一步失败都回滚，**不会出现“扣了能量没拿到 attempt”**。
  - attempt 字段：`id`、`account_id`、`created_at`、`expires_at`（`now + ITALK_ATTEMPT_TTL_S`，默认 900 秒 / 15 分钟）、`warmup_claimed_at`、`warmup_done_at`、`practice_claimed_at`、`practice_done_at`。
  - 能量在 `start` 时即扣除，**不因 attempt 过期或分析失败而退回**（与产品既有规则“点击开始即扣 5 点能量，不论是否完成”一致）。
  - 全局未过期 attempt 总数上限默认 8：本地单用户窗口内连续发起 8 个未完成 attempt 后会暂时 `ATTEMPT_BUSY`，等待最早一个过期（15 分钟）后恢复。该上限用于限制并发占位与内存/文件压力。
- **step 领取与释放**：
  - `warmup/analyze`、`practice/analyze` 新增 multipart 字段 `attempt_id`（普通账号**必填**）。
  - `claim` 使用条件更新 `SET warmup_claimed_at = now WHERE ... AND warmup_claimed_at IS NULL AND expires_at > now`；重复提交 → `409 ATTEMPT_ALREADY_CLAIMED`；过期 → `409 ATTEMPT_EXPIRED`；缺失 → `409 ATTEMPT_REQUIRED`；不存在或不属于当前账号 → `409 ATTEMPT_INVALID`。
  - `practice` 额外要求 `warmup_done_at IS NOT NULL`，否则 `409 WARMUP_REQUIRED`（“请先完成 30 秒热身分析，再提交 90 秒实战。”）。
  - 分析成功：写入 `warmup_done_at` / `practice_done_at`（`mark_attempt_step_done`），并把完整响应 JSON 写入 `analysis_results(attempt_id, kind, status='done')`；同一 step **不会再次调用模型**。
  - 分析失败/异常（含排队超时、预算不足、音频校验失败、模型异常）：释放该 step 的 claim（`*_claimed_at = NULL`），`analysis_results` 标记 `failed`（不覆盖已 `done` 的结果），**同一 attempt 内可重试**；已经完成过的 step 不会被释放（`warmup_done_at` 保持）。
  - **幂等重放与断连恢复（2026-12-27 新增）**：analyze 入口在 claim 之前先查 `analysis_results(attempt_id, kind, user_id)`（仅 `enforce_attempt=True` 的普通账号流程）：
    - 若已 `status='done'` 且存在结果 JSON → 直接 `200` 返回已存结果（响应头 `X-Analysis-Replay: 1`），**不重复扣费/不重复调用模型**；
    - 若 `status='running'` 且更新时间在 `ITALK_ANALYSIS_TIMEOUT_S + 30s` 内 → `409 ANALYSIS_RUNNING`（`Retry-After: 3`，不释放/重复领取 claim）；
    - 若 `failed` 或过期 `running`（如函数被杀）→ 不阻止正常 claim 重试；`running` 超过预算+宽限会被 `GET /api/analysis/result` 判为 `failed(Code=STALE_RUNNING)`。
  - 当前 `running` 标记在 `analysis_guard` 成功拿槽/claim 之后、转码与模型调用之前写入；成功保存最终响应，超时（`TIMEOUT_504`）与异常在端点 `except` 中标记 `failed`。保存结果失败仅记 warning 日志，不影响分析响应。
  - 结果存放在 `analysis_results` 表（只允许本人查询；`GET /api/analysis/result?attempt_id=...&kind=warmup|practice`，活动会话鉴权，`Cache-Control: no-store`），详见 9.6、10.2 与 11.3。
  - 已完成的 attempt 不会被“关闭”；其行在 TTL 内仍计入全局活跃数，TTL 后自然不再计数。当前没有物理清理任务（见 17 节）。
- **沙盒例外**：本地测试模式下 `X-iTALK-User-Id: test-sandbox-user` 的请求 `enforce_attempt=False`——不需要 `attempt_id`，也不占用/校验 attempt；但仍会经过并发槽、每日预算与每用户日上限。测试模式下 START 仍可创建 attempt（若前端/工具调用），只是分析不强制。生产关闭测试模式后该例外不可用。
- **本地测试台直注豁免**（2026-12-27 补）：测试台启用时前端 `getScopedHeaders` 自动附加 `X-iTALK-Test-Bypass: 1`；服务器**仅当 `ITALK_ALLOW_TEST_MODE=1` 且非 production** 时据此对 analyze 设 `enforce_attempt=False`。用于保持旧测试台（含「正式账号 production」目标与「直达实战」）不经 `practice/start` 直接注入音频的用法；`ITALK_ALLOW_TEST_MODE=0`/production 下该头完全无效（实测 on→200、off→409 `ATTEMPT_REQUIRED`）。

### 9.3 全局并发槽（`llm_slots`）

- 默认容量 `ITALK_LLM_CONCURRENCY=2`；`init_db()` 按当前值预置 `slot_no = 1..N`，每次获取时也会 `INSERT OR IGNORE` 补齐到当前容量。表：`llm_slots(slot_no PK, holder_id, expires_at)`。
- 获取：`BEGIN IMMEDIATE` 查找 `slot_no <= capacity` 且（`holder_id IS NULL` 或 `expires_at` 已过）的最小槽位；条件更新写入 `holder_id`（本次请求随机 UUID）与 `expires_at = now + ITALK_LLM_SLOT_TTL_S`（默认 120 秒，最小 5）；更新成功才视为拿到。
- 等待：最多等待 `ITALK_LLM_WAIT_MAX_S`（默认 20 秒）后超时 → `429 LLM_BUSY`，响应头 `Retry-After: 10`；等待期间轮询获取（等待上限 ≥ 1 秒时每 0.5 秒，< 1 秒时每 0.1 秒）。
- 释放：在分析结束的 `finally` 中按 `slot_no + holder_id` 条件清空；任何成功/失败/异常路径都会释放；若进程崩溃，槽位在 TTL（120 秒）后自动可被抢占。
- 并发槽覆盖 `warmup/analyze` 与 `practice/analyze` 两个入口（也覆盖模型退化为规则兜底的情况——通过 claim 进入 `analysis_guard` 后就先占槽，并在拿到槽后计预算；claim 失败的请求不占槽、不耗预算）。

### 9.4 每日预算与每用户上限

- **全局每日分析预算**：`ITALK_DAILY_ANALYSIS_BUDGET` 默认 `60`（单位：分析次数，一次 warmup 或 practice 提交各算 1 次，**不是 token 数**）。按 **Asia/Shanghai 自然日**（`day = UTC+8 日期`）计，`llm_usage_daily` 每天一行。
  - 获取许可时原子 `UPDATE llm_usage_daily SET analyses_started = analyses_started + 1 WHERE day=? AND analyses_started < ?`，失败即 `503 DAILY_BUDGET_EXHAUSTED`（“今日试用算力已用完，明天 00:00 恢复，感谢理解！”）。
  - 成功完成后 `analyses_completed += 1`；`analyses_started` 在拿到许可时即增加（即便后续分析失败也计数并占用预算）。
  - `analyses_started` 同时被用作预算判断；`model_calls / prompt_tokens / completion_tokens` 由 `ai_clients` 成功拿到模型响应后尽力累计（`db.record_llm_usage`），不计入预算判断，仅用于管理台今日用量展示。
  - `ITALK_DAILY_ANALYSIS_BUDGET <= 0` 时 `consume_daily_budget()` 直接返回 `False`，所有分析请求都会得到 `503 DAILY_BUDGET_EXHAUSTED`（见 9.8 止血）。
- **每用户每日上限**：`ITALK_USER_DAILY_ANALYSES` 默认 `8` 次/自然日（Asia/Shanghai）；用 `rate_limits` 的 `analysis-day:{user_id}:{day}` 固定窗口桶计数。达到上限 → `429 USER_DAILY_LIMIT`（“今日个人分析次数已达上限，明天再来继续练习吧。”）。该计数在拿到许可时自增，失败不退回。
- **执行顺序**：claim attempt → 等并发槽 → 每用户日上限 → 全局日预算 → 计用户日桶。任一步失败都会先回滚已拿到的资源：释放槽位、释放 attempt claim；已自增的计数（用户日桶/预算）在失败路径中不会自增（用户日桶在预算成功后才 bump）。
- **补充**：`llm_usage_daily` 的 `analyses_started` 与每用户日桶都是“已受理次数”，不是“成功次数”；`analyses_completed` 才是成功次数。
- 游客不经过本节的任何一层（零模型调用）；测试沙盒经过槽/预算/用户日上限，但不占用 attempt。

### 9.5 频控与其它限流

- 登录/注册/找回的频控见 7.5；周报刷新与游客 IP 限流见下表。`LOGIN_LOCKED`、`RATE_LIMITED`、`LLM_BUSY` 等 429 带 `Retry-After`（秒）；`USER_DAILY_LIMIT` 为 429 但**不带** `Retry-After`（提示次日恢复）；`ATTEMPT_BUSY` 为 409 且带 `Retry-After: 10`。
- 分析入口没有单独的“每分钟请求”桶；它由 attempt（每步一次）、每用户日上限与全局并发槽共同限制。

### 9.6 请求超时与取消

- **整请求超时（已实现）**：两个 analyze 端点用 `asyncio.wait_for` 包住「attempt claim → 并发槽等待 → attempt claim 校验 → 评测 → 切片」全程，默认 **`ITALK_ANALYSIS_TIMEOUT_S=100` 秒**（最小 5 秒；`asyncio.wait_for` 兼容 Python 3.10）。超时后协程被取消，`analysis_guard` 的 `finally` 释放 attempt claim 与并发槽，端点返回 `504`（`HTTPException` 形式：`{"detail":"本次分析超时了，请稍后重试；本次分析凭证已释放，不会重复扣减能量。"}`，**无 `code` 字段**）。
  - 该 504 不会退回已扣的 5 点能量（能量在 `practice/start` 时已消耗），也不会退回已自增的当日用户分析计数与每日预算计数（它们按“已受理”计）；同一 attempt 的 claim 已释放，可用**同一个 `attempt_id` + 同一份录音重试**。
  - 前端 `isRetryableAnalyzeError` 把 504 视为可重试：保留内存中的 MP3/WAV 录音、展示“重试提交本次录音”卡片，复用同一 `attempt_id`（`app.js`）。对 429/502/503（非 `DAILY_BUDGET_EXHAUSTED`）/网络错误/`409 ANALYSIS_RUNNING` 同样保留录音可重试；`ANALYSIS_RUNNING` 的重试卡标题为「AI 仍在后台生成，你的…已保留」。
- **客户端/链路断连自动恢复（2026-12-27 新增）**：线上观测到请求约 61 秒时浏览器报 `Failed to fetch`，而后端仍在 85 秒完成并落库。**后端能完成说明 EdgeOne 函数并未在 60 秒被杀死**；原 `cloudFunctions.maxDuration: 120` 本就是当前 schema 的合法值（默认 30s、范围 10–120s）。60 秒断连更可能来自 **iOS Safari/WebKit 默认请求超时约 60 秒** 或链路空闲超时（待 `curl` 与真机 Safari 对照确认）。`edgeone.json` 原文件唯一无效字段是**根级** `overseasRegions`（当前 schema 为 `cloudFunctions.regions.overseas`；根级被忽略，而默认海外地域本就是 `ap-singapore`）。真正解决结果丢失的是恢复链路：
  - `edgeone.json` 按当前官方 schema 整理为 `cloudFunctions.maxDuration = 120` + `cloudFunctions.regions.overseas = ["ap-singapore"]`（旧 `cloudFunctions.python.maxDuration` / `overseasRegions` 仅作兼容映射并会产生弃用告警）；后端 100 秒预算保留，与 120 秒上限留 20 秒余量。**不把 60 秒断连归因于该配置。**
  - 前端 `recoverAnalyzedResult()`：当失败为可重试错误、存在 `attempt_id`、非 429、非后端明确 504（`detail` 含「本次分析超时」），且已等待 ≥25 秒或 `code=ANALYSIS_RUNNING` 时，不立即弹重试卡，而是每 1.5 秒轮询 `GET /api/analysis/result` 最长约 55 秒；取到 `done` 直接走正常成功渲染（热身弹窗 / 实战反馈页），`failed`、`none`、连续 3 次轮询网络错误或登录失效则回退到原重试卡。恢复成功不会重复扣能量或重复调用模型。因此即使 iOS Safari 仍在约 60s 断开原 fetch，85s 写回的结果仍会在轮询中被取回并正常展示。
  - 后端在请求开始时写入 `running`，成功时保存完整响应 JSON；超时/异常标记 `failed`。同一 `attempt_id + kind` 已 `done` 的重复 analyze 直接返回已存结果；有效 `running` 返回 `409 ANALYSIS_RUNNING`。因此即使用户手动点「重试提交本次录音」，也不会重新跑一遍模型或丢失已完成的评分。
  - 该恢复依赖 `analysis_results` 表：SQLite 由 `init_db()` 幂等建表；EdgeOne PG 需执行 `migrations/005_analysis_results.sql`（005 未执行时保存/查询均 best-effort 降级，原有分析链路与重试卡不受阻断）。保存时顺带清理 48 小时前记录，避免无限增长。
- 前端仍未使用 `AbortController` 主动中止 `fetch`：正常 504 由后端返回；若网关仍提前断开，则由上述轮询恢复兜底，而不是依赖浏览器端超时。
- `ai_clients` 的 StepFun 单次尝试新增总预算 `ITALK_STEPFUN_TOTAL_TIMEOUT_S=30`、单个 OMNI 分片新增 `ITALK_OMNI_CHUNK_TOTAL_TIMEOUT_S=30`（见 13.2 与 [技术架构](./iTALK_MVP_Tech_Architecture.md) 2.1 节）；长音频 StepFun 失败后跳过整段 OMNI，直接走停顿分片 OMNI，并用 `duration_hint_s` + `_force_bisect_audio()` 防止退化为整段 `single_pure_omni`，避免 38s 读超时 + 21s 写超时 + 19s 分片重试叠加成 79 秒 ASR。100 秒仍是服务端分析入口的整体超时预算，低于 EdgeOne 120 秒函数上限（见第 15 节）。
- `LLM_BUSY` / `RATE_LIMITED` / `USER_DAILY_LIMIT` / `ATTEMPT_BUSY` / `DAILY_BUDGET_EXHAUSTED` 的响应均保留原始 `detail` 与 `code`；前端在 429/504/网络错误时保留录音并允许用**同一个 `attempt_id`** 重试（`ATTEMPT_BUSY` 是 409，当前前端按 409 失效处理，需回首页重新开始；见 [design.md](./design.md)）。

### 9.7 周报刷新

- `GET /api/weekly-report?refresh=true` 走 `weekly-refresh:{user_id}` 桶：**每用户 10 分钟 1 次**；超限 `429 RATE_LIMITED` + `Retry-After`。
- **已知缺口（待补齐）**：周报（含懒生成与 `refresh=true` 强制刷新）触发的 LLM 调用**尚未纳入 `llm_slots` 并发槽与 `llm_usage_daily` 日预算**；当前只对 refresh 做了每用户 10 分钟节流。此项列入第 15 节待补齐，管理员日常应以日预算与账户治理为主。

### 9.8 紧急止血（运维手册）

当前没有单一“总开关”接口；以下均为可立即生效的配置/管理动作（修改 env 后需重启进程）：

| 症状 | 止血动作 |
| :--- | :--- |
| 模型账单异常飙升 / 疑似被刷 | 把 `ITALK_DAILY_ANALYSIS_BUDGET` 设为 `0` 并重启 → 所有分析入口返回 `503 DAILY_BUDGET_EXHAUSTED`；或设 `ITALK_LLM_CONCURRENCY=1` 降并发；必要时直接停进程。 |
| 新注册异常 | 管理员在 `/admin` 关闭报名（`signup_open=false`）；轮换邀请码（旧码立即失效）；对可疑账号 `disable`（释放席位 + 撤销会话）。 |
| 手势/管理员 token 暴力破解 | 自动 **2 次/60 秒**登录锁（`LOGIN_LOCKED`，管理员手势与 `ADMIN_TOKEN` 共用守卫）已生效；可对可疑账号 `revoke-sessions`，普通用户指导走邮箱重置；管理员需检查 `.env` 的 `ADMIN_TOKEN` 并轮换（重启生效）、必要时关闭 `ITALK_LOCAL_ADMIN_BOOTSTRAP`。 |
| 本地测试后门误开 | 设 `ITALK_ALLOW_TEST_MODE=0`、`ITALK_LOCAL_ADMIN_BOOTSTRAP=0`、`ITALK_DEV_ECHO_OTP=0`，并设 `ITALK_ENV=production`（此值会强制关闭测试模式与本地 ADMIN seed）。 |
| 游客滥用 | 调低 `ITALK_GUEST_MAX_PER_IP_DAY`（默认 5）或暂关注册；游客本身零模型成本，仅占少量 DB 行。 |
| 分析请求长时间挂起 | 已内置 100 秒整请求超时（504）；如需更短可调低 `ITALK_ANALYSIS_TIMEOUT_S`（最小 5 秒）。 |

---

## 10. 数据模型

### 10.1 总览

- 存储：**本地 SQLite**（`prototype-py/data/italk.db`）；`init_db()` 幂等建表/迁移，应用启动时执行。EdgeOne PostgreSQL 的迁移脚本见第 15 节（`migrations/001_init_pg.sql` + `002_rpc_functions.sql` + 增量 `003/004/005`），生产需先执行迁移再启用 `analysis_results` 恢复能力。
- 原有 6 张表**结构未改**：`profiles`、`practice_sessions`、`weekly_reports`、`daily_combo_overrides`、`user_achievements`、`analysis_timings`（完整字段见 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md) 第 6 节）。
- 新增 **12 张表**：`accounts`、`trial_seats`、`trial_config`、`email_otps`、`auth_sessions`、`rate_limits`、**`login_guards`**（v1.1 新增）、`practice_attempts`、`llm_slots`、`llm_usage_daily`、`guest_trials`、`audit_events`。
- 可观测/恢复 **2 张表**：`analysis_logs`（阶段耗时与诊断，`003_analysis_logs.sql`）、`analysis_results`（按 `(attempt_id, kind)` 保存最终响应 JSON 与 `running/done/failed` 状态，`005_analysis_results.sql`）。
- 关联关系：`accounts.id` 即业务 `user_id`；每个账号在 `profiles` 中有一行同 `id` 记录；`practice_sessions.user_id`、`weekly_reports.user_id` 等沿用该 id。原有本地用户 `local-mvp-user` 与测试沙盒 `test-sandbox-user` 仍保留（测试模式用），真实注册账号使用各自 UUID。
- 无外键约束：使用应用层校验与事务保证一致性；SQLite 使用 `BEGIN IMMEDIATE` 串行化写事务（单机单进程原型）。

### 10.2 新增表 DDL（与 `db.init_db()` 一致）

```sql
-- 账号（role: user | admin；status: active | pending_review | disabled）
create table accounts (
  id text primary key,
  role text not null default 'user',
  username text unique,                    -- 本地仅管理员 ADMIN_JZ 使用；普通用户为 NULL
  email text not null,                     -- 清理后的小写邮箱；ADMIN_JZ 本地 seed 为 admin@italk.local
  email_canonical text not null unique,    -- 去 +tag / Gmail 去点后的唯一键
  status text not null default 'active',
  gesture_hash text,                       -- PBKDF2-HMAC-SHA256(200k, salt + pepper) hex
  gesture_salt text,                       -- 16 字节随机 salt（hex）
  gesture_updated_at text,
  signup_device_hash text,                 -- HMAC(italk_device token)
  signup_ip_hash text,                     -- HMAC(client ip)，不存明文 IP
  signup_ua_hash text,
  flags text not null default '{}',        -- JSON: shared_ip / device_reused_history / local_admin ...
  created_at text not null,
  last_login_at text
);
create unique index idx_accounts_device_active
  on accounts(signup_device_hash)
  where signup_device_hash is not null and status != 'disabled';

-- 20 席（init_db 预置 seat_no 1..20）
create table trial_seats (
  seat_no integer primary key,
  account_id text unique,
  assigned_at text
);

-- 试用配置（固定单行 id=1；初始 signup_open=0、无邀请码）
create table trial_config (
  id integer primary key check (id = 1),
  signup_open integer not null default 0,
  invite_code_hash text,                   -- 只存 HMAC 摘要；明文只在 rotate 响应返回一次
  invite_expires_at text,
  updated_at text
);

-- 邮箱验证码（purpose: signup | reset；只存 HMAC 摘要）
create table email_otps (
  id text primary key,
  email_canonical text not null,
  purpose text not null,
  code_hash text not null,
  expires_at text not null,
  attempts integer not null default 0,
  consumed_at text,
  created_at text not null
);
create index idx_email_otps_lookup on email_otps(email_canonical, purpose, created_at);

-- 登录会话（只存 token SHA-256）
create table auth_sessions (
  token_hash text primary key,
  account_id text not null,
  created_at text not null,
  expires_at text not null,
  revoked_at text,
  ip_hash text,
  last_seen_at text
);
create index idx_auth_sessions_account on auth_sessions(account_id);

-- 固定窗口频控（bucket 形如 signup-otp:email:x / login-ip:hash / analysis-day:uid:day）
create table rate_limits (
  bucket text primary key,
  window_start text not null,
  count integer not null default 0
);

-- 登录守卫（v1.1 新增）：每账号或未知标识 2 次失败 -> 锁 60 秒
-- guard_key = acct:<account_id> 或 ident:<HMAC(identifier)>；管理员手势与 ADMIN_TOKEN 共用
create table login_guards (
  guard_key text primary key,
  fail_count integer not null default 0,
  locked_until text
);

-- 一次闭环的练习凭证（warmup/practice 各 claim 一次）
create table practice_attempts (
  id text primary key,
  account_id text not null,
  created_at text not null,
  expires_at text not null,
  warmup_claimed_at text,
  warmup_done_at text,
  practice_claimed_at text,
  practice_done_at text
);
create index idx_attempts_account on practice_attempts(account_id, expires_at);
create index idx_attempts_expires on practice_attempts(expires_at);

-- 全局 LLM 并发槽（默认容量 2；holder/expires_at 过期可抢占）
create table llm_slots (
  slot_no integer primary key,
  holder_id text,
  expires_at text
);

-- 每日模型用量（day 为 Asia/Shanghai 日期）
create table llm_usage_daily (
  day text primary key,
  analyses_started integer not null default 0,
  analyses_completed integer not null default 0,
  model_calls integer not null default 0,
  prompt_tokens integer not null default 0,
  completion_tokens integer not null default 0,
  updated_at text default current_timestamp
);

-- 游客试玩（设备哈希唯一；同 IP 每日次数走 rate_limits）
create table guest_trials (
  device_hash text primary key,
  ip_hash text,
  created_at text not null,
  completed_at text
);

-- 审计事件（只写不读；IP 仅哈希）
create table audit_events (
  id integer primary key autoincrement,
  account_id text,
  kind text not null,
  ip_hash text,
  meta text,
  created_at text default current_timestamp
);

-- 分析结果恢复（2026-12-27 新增；attempt_id + kind 唯一）
-- status: running | done | failed；result_json 仅在 done 时写入完整响应 JSON
create table analysis_results (
  attempt_id text not null,
  kind text not null,                      -- warmup | practice
  user_id text not null,
  status text not null default 'running',
  result_json text,
  error_code text,
  error_msg text,
  created_at text not null,
  updated_at text not null,
  primary key (attempt_id, kind)
);
create index idx_analysis_results_user_updated
  on analysis_results(user_id, updated_at desc);
```

### 10.3 字段取值约定

| 字段 | 取值 |
| :--- | :--- |
| `accounts.role` | `user` / `admin`（`admin` 由本地 bootstrap 或（待实施）生产管理员开通产生） |
| `accounts.status` | `active`（可完整使用）/ `pending_review`（可登录，业务接口 403）/ `disabled`（不可登录；会话失效） |
| `accounts.flags` | `shared_ip`（同 IP 24h 内第 2+ 注册）、`device_reused_history`（曾用同设备被停用后再次注册）、`local_admin`（本地 seed 的 ADMIN_JZ） |
| `login_guards.guard_key` | `acct:<account_id>`（已知账号，含 ADMIN_JZ；手势与 ADMIN_TOKEN 共用）或 `ident:<HMAC(identifier)>`（未知标识）；`fail_count` 失败次数，`locked_until` 锁定截止（ISO UTC）；2 次失败写 60 秒锁，过期行在下次检查时删除 |
| `email_otps.purpose` | `signup`（注册）/ `reset`（忘记手势；管理员账号不发码、不生效） |
| `trial_config.signup_open` | `0/1`；注册开放还需 `seats_remaining > 0` 与邀请码有效 |
| `guest_trials.completed_at` | 仅在调用 `POST /api/guest/complete` 时写入；**当前前端不调用**，界面完成试玩时保持 NULL；不影响“已用”判断（有行即已用） |
| `llm_usage_daily.day` | `(UTC now + 8h).date()`，即 Asia/Shanghai 自然日 |

### 10.4 原子操作与事务边界

| 操作 | 位置 | 事务/并发控制 |
| :--- | :--- | :--- |
| 抢席注册 | `auth.redeem_signup` | 单 `BEGIN IMMEDIATE` 事务：邀请码校验 → OTP 校验/消费 → 邮箱/设备复核 → 选最低空席 → 写 accounts、trial_seats、profiles、audit → 提交；OTP 校验失败时仅提交失败计数再抛错；`IntegrityError` 映射 `EMAIL_TAKEN`/`DEVICE_USED` |
| 登录手势校验 | `auth.login` | 先确定守卫键（`acct:<id>` 或 `ident:<HMAC>`）→ 检查锁定 → 校验手势 → 失败时 `_record_login_failure`（`BEGIN IMMEDIATE` 写 `login_guards`，第 2 次写 60 秒 `locked_until`）→ 成功清守卫并更新 `last_login_at`；普通账号由 main 建会话；管理员只签发 `admin_challenge`（不建会话）；会话创建独立事务 |
| 管理员二步验证 | `auth.verify_admin_token` | 先 HMAC 校验 `challenge` 与 5 分钟 TTL（失效/篡改 → `ADMIN_CHALLENGE_INVALID`）→ 守卫锁定检查 → 常量时间比较 `ADMIN_TOKEN` → 失败审计 `admin_token_fail` 并 `_record_login_failure`（与手势共用守卫）→ 成功清守卫、更新 `last_login_at`、审计 `admin_2fa_success`；随后 main 建会话 |
| 登录守卫记录/清理 | `_record_login_failure` / `_clear_login_guard` | 记录用 `BEGIN IMMEDIATE`：若已锁直接返回剩余秒数；否则 `fail_count+1`，达到 2 写 `locked_until=now+60s`；过期锁在下次检查时删除；成功登录（普通）、OTP 重置、管理员二步成功清 `acct:<id>` 行 |
| 本地 ADMIN_JZ seed/迁移 | `auth.ensure_local_admin`（启动 lifespan） | 每次启动：新建 ADMIN_JZ（审计 `local_admin_bootstrap`）或把旧 `ADMIN` 就地迁移为 ADMIN_JZ（`local_admin_migrated`）或重写既有 ADMIN_JZ 的固定 Z hash（`local_admin_gesture_refresh`）；均单事务提交 |
| 会话创建/撤销 | `auth.create_session` / `revoke_*` | 单条 INSERT/UPDATE 后提交；重置手势在同一事务里更新 salt 并撤销全部会话 |
| OTP 签发 | `auth.issue_otp` | 先消费该邮箱同用途旧未消费码，再插入新码；同一事务提交 |
| 修改手势 | `auth.reset_gesture_via_code` | `BEGIN IMMEDIATE`：消费 reset OTP → 更新 gesture → 撤销全部会话 → audit → 提交；随后清空 `acct:<id>` 登录守卫与旧 `gesture-fail` 桶并创建新会话；管理员账号被排除（不发码、不生效） |
| 扣能量 + 建 attempt | `llm_guard.start_practice_attempt` | `BEGIN IMMEDIATE`：对齐每日状态 → 全局活跃 attempt 上限 → 能量检查/扣除 → 插入 attempt → 提交；失败全部回滚 |
| claim step | `llm_guard.claim_attempt_step` | 条件 `UPDATE ... WHERE claimed IS NULL AND expires_at > now`，`rowcount==0` 判重复/过期；`practice` 另查 `warmup_done_at` |
| 完成/释放 step | `mark_attempt_step_done` / `release_attempt_claim` | 单条 UPDATE，幂等；仅在对应 claim 存在时释放 |
| 分析结果标记/保存 | `db.mark_analysis_result_running` / `save_analysis_result` / `mark_analysis_result_failed` | SQLite `INSERT ... ON CONFLICT(attempt_id, kind) DO UPDATE`；`mark_failed` 与 `mark_running` 不会覆盖 `done` 结果；PG 走 `pg_client.upsert/update`，均 best-effort（失败只记 warning，不影响分析主链路） |
| 分析结果读取 | `db.get_analysis_result` | 按 `(attempt_id, kind, user_id)` 读取；只返回本人结果；不存在返回 `None`；`running` 是否过期由端点按 `updated_at` 判定 |
| 获取并发槽 | `llm_guard._try_acquire_slot` | `BEGIN IMMEDIATE` 选槽 + 条件 UPDATE（`holder_id IS NULL OR expires_at < now`）；`rowcount==1` 才算成功 |
| 消费每日预算 | `llm_guard.consume_daily_budget` | `BEGIN IMMEDIATE` 惰性建当日行 + 条件 UPDATE `analyses_started < limit`；`rowcount==1` 才算成功 |
| 审批/停用/启用 | `auth.admin_*` | 各自事务内更新账号状态、`trial_seats`、`auth_sessions` 与 audit；`enable` 无空席时 `SEAT_FULL` 回滚 |
| pending 超时清理 | `auth.expire_stale_pending` | 单事务批量：逐账号置 disabled、释放席位、撤销会话、写 audit；在读取试用状态时惰性触发 |
| 游客启动 | `auth.start_guest` | 先 IP 计数 → 检查设备行 → 插入（主键冲突映射 `GUEST_USED`）；无独立事务包裹 IP 计数 |

> 这些 `BEGIN IMMEDIATE` 语义在单机 SQLite 原型内成立；迁移 PostgreSQL 时需改为事务 + 行锁/唯一约束/原子条件更新（见第 15 节，待实施）。

---

## 11. API 一览

### 11.1 约定

- 所有 API 前缀 `/api/`，JSON 请求/响应（音频与表单除外）。**无认证 API 文档**：`docs_url` / `redoc_url` / `openapi_url` 已在 FastAPI 关闭。
- 需要登录的接口通过 `italk_session` Cookie 认证；被拒绝时返回 `401 {"detail": "...", "code": "AUTH_REQUIRED"}`。
- 错误响应：
  - 新用户系统与限额模块抛 `ApiError` → `{"detail": "<中文说明>", "code": "<大写错误码>"}`；带 `retry_after` 时响应头包含 `Retry-After: <秒>`。
  - 既有接口的 `HTTPException` → `{"detail": "<说明>"}`（无 `code`），如音频校验 400、换一换超限 409、测试模式未开启 403、切片不存在 404。
- 跨站防护：所有非 GET/HEAD/OPTIONS 的 `/api/*` 请求若带 `Origin` 头，其 host 必须等于请求 `Host` 或 `ITALK_PUBLIC_ORIGIN` 的 host，否则 `403 {"detail":"请求来源校验失败。","code":"BAD_ORIGIN"}`；Cookie 为 `HttpOnly; SameSite=Lax`。响应统一加 `X-Content-Type-Options: nosniff`、`Referrer-Policy: same-origin`、`X-Frame-Options: DENY`。CORS 通配已移除（本地同源访问；跨域前端不适用）。
- 认证依赖：`_require_active_user_id`（有效会话 + `status=='active'`）；`_require_admin`（活动账号 + `role=='admin'`）；本地测试沙盒头部可替代活动账号（仅用户接口）。

### 11.2 公开接口（无需登录）

| 方法与路径 | 请求要点 | 响应要点 / 错误 |
| :--- | :--- | :--- |
| `GET /api/auth/session` | —（会下发/刷新设备 Cookie） | 未登录：`200 {authenticated:false, trial, admin_setup_available:false}`；已登录：`{authenticated:true, account, trial, is_admin, admin_setup_available:false}`。`admin_setup_available` 仅为兼容字段，**恒 false** |
| `POST /api/auth/signup/request-code` | `{email, invite_code}` | `{ok, resend_after_s}` + 可选 `dev_code`；`SIGNUP_CLOSED / INVITE_INVALID / INVITE_EXPIRED / SEAT_FULL / EMAIL_TAKEN / DEVICE_USED / EMAIL_INVALID / DISPOSABLE_EMAIL / RATE_LIMITED / MAIL_*` |
| `POST /api/auth/signup/verify` | `{email, invite_code, code, gesture}` | 注册并登录：`{ok, authenticated, account, trial, is_admin, admin_setup_available:false}`；错误见 4.2 |
| `POST /api/auth/login` | `{identifier, gesture}` | **普通账号成功**：`{ok, authenticated, account, trial, is_admin:false, admin_setup_available:false}` 并种会话。**管理员正确手势**：`200 {ok:true, requires_admin_token:true, admin_challenge, identifier:"ADMIN_JZ"}`，不建会话、不设会话 Cookie。错误：第 1 次失败 `401 LOGIN_FAILED`；第 2 次 `429 LOGIN_LOCKED` + `Retry-After`；`ACCOUNT_DISABLED`(403)、`RATE_LIMITED`(429)，管理员未配 token `ADMIN_TOKEN_UNCONFIGURED`(503) |
| `POST /api/auth/admin/verify-token` | `{challenge, token}` | 管理员二步：成功返回普通登录响应（含 `is_admin:true`、`admin_setup_available:false`）并种会话；`ADMIN_TOKEN_INVALID`(401)、第 2 次 `LOGIN_LOCKED`(429)、`ADMIN_CHALLENGE_INVALID`(400)、`ADMIN_TOKEN_UNCONFIGURED`(503)、`ACCOUNT_DISABLED`(403) |
| `POST /api/auth/login/request-code` | `{email}` | 恒 `{ok, resend_after_s}`（+可选 `dev_code`）；`RATE_LIMITED`；不暴露邮箱是否存在；**管理员账号不发 reset 码**（无 `dev_code`） |
| `POST /api/auth/login/verify-code` | `{email, code, gesture}` | 普通账号重置手势并登录：`{ok, authenticated, account, trial, is_admin:false, admin_setup_available:false}`；`OTP_* / RATE_LIMITED / GESTURE_*`；**管理员账号无效**（统一 `400 OTP_INVALID`，不改手势） |
| `POST /api/auth/logout` | — | `{ok:true}`；撤销当前会话并清 Cookie；前端回 landing |
| ~~`POST /api/auth/admin/first-gesture`~~ | — | **已删除**（实测 404）；无首次设置流程；`admin_setup_available` 恒 false |
| `GET /api/trial/status` | — | `{trial:{seat_limit, seats_taken, seats_remaining, signup_open, invite_expires_at, guest_available}}` |
| `GET /api/guest/status` | —（设备 Cookie） | `{available, trial}` |
| `POST /api/guest/start` | `{}`（设备 Cookie） | `{started, guest_trial_id, combo, warmup_seconds:30, practice_seconds:90, notice}`；`GUEST_USED / RATE_LIMITED / DEVICE_MISSING` |
| `POST /api/guest/complete` | `{}` | `{ok:true}` |
| `GET /api/health` | — | `{status:"ok"}`（不再返回模型/测试模式状态） |
| `GET /`、`GET /admin`、`GET /static/*` | — | `index.html` / `admin.html` / 静态资源；`/admin` 在 `admin.html` 不存在时 404 |
| `GET /test` | — | 测试模式开启时 307 → `/?test=1`；否则 403 |

### 11.3 用户接口（活动账号）

| 方法与路径 | 变化 / 要点 |
| :--- | :--- |
| `GET /api/bootstrap` | 需登录；内容与既有相同（profile、shop_items、daily_combo、achievements 等） |
| `POST /api/profile/settings` | 需登录；`{practice_language}`，行为不变 |
| `POST /api/practice/start` | **改为** `llm_guard.start_practice_attempt`：返回 `attempt_id`、`attempt_expires_at`、`energy_spent`、`profile`、`shop_items`；`ATTEMPT_BUSY / ENERGY_INSUFFICIENT` |
| `POST /api/shop/purchase` | 需登录；行为不变（能量/盾牌兑换） |
| `POST /api/daily-combo/reroll` | 需登录；每日 1 次；超限仍为 HTTPException 409 `{"detail":...}` |
| `GET /api/prompt/warmup/{code}`、`GET /api/prompt/practice/{code}` | 需登录（测试沙盒头部亦可） |
| `POST /api/warmup/analyze` | multipart 新增 `attempt_id`（普通账号必填）；`analysis_guard(kind="warmup")`；音频校验仍为 HTTPException 400；整请求超时 100s → `504 {"detail": ...}`（无 `code`） |
| `POST /api/practice/analyze` | multipart 新增 `attempt_id`；`analysis_guard(kind="practice")`；需先完成 warmup；音频校验同上；整请求超时 100s → 504 |
| `GET /api/analysis/result?attempt_id=...&kind=warmup|practice` | 需登录；只返回本人结果，`Cache-Control: no-store`；`{"status":"done","result":<完整响应>}` / `{"status":"running"}` / `{"status":"failed","code":...,"message":...}` / `{"status":"none"}`；`kind` 非法 → `400 INVALID_ANALYSIS_KIND`；`running` 超过 `ITALK_ANALYSIS_TIMEOUT_S + 30s` → `failed(STALE_RUNNING)`。用于约 60s 断连后自动取回评分，不消耗能量/预算 |
| `POST /api/sessions/{session_id}/reflect` | 需登录；`save_reflection` 以 `user_id` 过滤归属，非本人 session 返回 404 |
| `GET /api/weekly-report` | 需登录；`?refresh=true` 每用户 10 分钟 1 次（`RATE_LIMITED`） |
| `GET /api/sessions` | 需登录；行为不变 |
| `GET /api/clips/{filename}` | **新增鉴权**：要求活动会话；仅当 `practice_sessions` 中存在该用户且 `highlight_clip_url`/`improve_clip_url` 指向该文件时可下载；否则 404。返回 `audio/mpeg`（MP3）或 `audio/wav`（WAV）；支持单段 `Range`（`206`/`416`，供 Safari/WebKit 媒体播放）；线上 Node 直出路由仅使用 `@edgeone/makers-pg@0.0.2` 支持的 `.in()` 双查询（禁止 `.or()`，2026-12-27 修复 0:00/0:00 播放失败），Blob 读取使用 `consistency:"strong"`。原 `/clips/*` 静态挂载已移除，切片 URL 改为 `/api/clips/<file>`（新评估结果与测试演示切片均使用新路径）。 |

**测试模式接口（`/api/test/*`）**：均要求 `ITALK_ALLOW_TEST_MODE=1` 且非 production；`GET /api/test/catalog`、`POST /api/test/build-combo`、`POST /api/test/mock-preview` 需要活动账号（本地测试台用 `X-iTALK-User-Id: test-sandbox-user` 头部映射沙盒），`POST /api/test/synthesize-speech`、`POST /api/test/reset`、`POST /api/test/seed`、`POST /api/test/profile-tune` 只校验测试模式开关；`/api/test/analyze` 不存在，测试音频走真实的 `/api/warmup/analyze` / `/api/practice/analyze`（沙盒免 attempt；测试台启用时另带 `X-iTALK-Test-Bypass: 1`，测试模式下同样免 attempt）。沙盒分析仍计入并发槽、每日预算与 `analysis-day:test-sandbox-user` 桶。**界面层 `/test` 需先登录**（未登录时 landing/登录门覆盖，不提供未登录入口）；**接口层**在测试模式开启时可直接用沙盒头映射（无需会话；其他取值或关闭时忽略），供本地开发/自动化；`ITALK_ENV=production` 强制关闭测试模式、沙盒头与 dev OTP。测试模式细节见 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md) 与 `test_support.py`。

### 11.4 管理员接口（`role='admin'`）

| 方法与路径 | 请求 | 响应要点 |
| :--- | :--- | :--- |
| `GET /api/admin/overview` | — | `{trial, accounts:[...], seats:[...20], pending_count, usage_today, invite_expires_at}`；`accounts` 不含手势哈希/salt；`usage_today` 为当日 `llm_usage_daily`（无记录时各计数为 0） |
| `GET /api/admin/logs` | `?limit=40` | `{logs:[...]}`；返回 `analysis_logs` 中最近评分请求的分阶段耗时、`reasoning_tokens`、`asr_retried` 与错误码（不含密钥、原音与完整逐字稿） |
| `POST /api/admin/invite/rotate` | 可选 `{expires_in_days}` | `{ok, invite_code, expires_at, trial}`；`invite_code` **仅此一次明文返回** |
| `POST /api/admin/settings` | `{signup_open?, invite_expires_in_days?, asr_engine?}` | `{ok, trial, asr}`；`invite_expires_in_days <= 0` 清除过期；`asr_engine` 支持 `omni` / `stepfun`（切至 `stepfun` 需已配置 `ASR_API_KEY`，持久化于 `trial_config.asr_engine`） |
| `POST /api/admin/accounts/{account_id}/approve` | — | `{ok, account, trial}`；`NOT_PENDING / ACCOUNT_NOT_FOUND` |
| `POST /api/admin/accounts/{account_id}/reject` | — | `{ok, account, trial}`；释放席位 + 撤销会话 |
| `POST /api/admin/accounts/{account_id}/disable` | — | `{ok, account, trial}`；释放席位 + 撤销会话；`CANNOT_DISABLE_ADMIN` |
| `POST /api/admin/accounts/{account_id}/enable` | — | `{ok, account, trial}`；无空席 `SEAT_FULL` |
| `POST /api/admin/accounts/{account_id}/revoke-sessions` | — | `{ok:true}` |

管理接口统一要求活动管理员会话；非管理员调用 `403 ADMIN_REQUIRED`；未登录 `401 AUTH_REQUIRED`。

### 11.5 错误码速查

| 类别 | 错误码（HTTP） |
| :--- | :--- |
| 会话/权限 | `AUTH_REQUIRED`(401)、`PENDING_REVIEW`(403)、`ACCOUNT_DISABLED`(403)、`ADMIN_REQUIRED`(403)、`ACCOUNT_NOT_FOUND`(404)、`BAD_ORIGIN`(403) |
| 注册/邀请/席位 | `SIGNUP_CLOSED`(403)、`INVITE_INVALID`(403)、`INVITE_EXPIRED`(403)、`SEAT_FULL`(409)、`EMAIL_TAKEN`(409)、`DEVICE_USED`(409)、`EMAIL_INVALID`(400)、`DISPOSABLE_EMAIL`(400)、`DEVICE_MISSING`(400) |
| 登录/手势 | `LOGIN_FAILED`(401)、`LOGIN_LOCKED`(429)、`GESTURE_INVALID`(400)、`GESTURE_WEAK`(400)；旧 `GESTURE_LOCKED` 已废止 |
| 管理员二步/状态机 | `ADMIN_TOKEN_INVALID`(401)、`ADMIN_CHALLENGE_INVALID`(400)、`ADMIN_TOKEN_UNCONFIGURED`(503)、`NOT_PENDING`(400)、`CANNOT_DISABLE_ADMIN`(400) |
| OTP/邮箱 | `OTP_INVALID`(400)、`OTP_EXPIRED`(400)、`OTP_TOO_MANY`(400)、`MAIL_UNAVAILABLE`(503)、`MAIL_SEND_FAILED`(503) |
| 游客 | `GUEST_USED`(409)、`RATE_LIMITED`(429) |
| attempt/限额 | `ATTEMPT_REQUIRED`(409)、`ATTEMPT_INVALID`(409)、`ATTEMPT_EXPIRED`(409)、`ATTEMPT_ALREADY_CLAIMED`(409)、`ANALYSIS_RUNNING`(409，带 `Retry-After: 3`)、`WARMUP_REQUIRED`(409)、`ATTEMPT_BUSY`(409)、`ENERGY_INSUFFICIENT`(409)、`LLM_BUSY`(429)、`USER_DAILY_LIMIT`(429)、`DAILY_BUDGET_EXHAUSTED`(503)、`INVALID_ANALYSIS_KIND`(400) |
| 通用频控 | `RATE_LIMITED`(429) |

> 未列入的既有 `HTTPException` 错误（音频过小/过大/无法解析、换一换超限、周报/会话不存在、测试模式未开启、`/admin` 页面缺失等）仍为 `{"detail": "..."}` 形式。`405`/`422` 为 FastAPI 默认行为。

---

## 12. 管理员与 `/admin` 管理台

### 12.1 ADMIN_JZ 账号（本地）

- **本地 seed / 迁移**（`.env` 设 `ITALK_LOCAL_ADMIN_BOOTSTRAP=1`，启动 `lifespan` 调 `ensure_local_admin()`）：
  - 不存在管理员 → 创建 `username='ADMIN_JZ'`、`email='admin@italk.local'`、`role='admin'`、`status='active'`、`flags.local_admin`、**不占 20 席**、免邀请码，并写入固定 Z 手势；
  - 存在旧 `username='ADMIN'` 的 admin → **就地迁移**为 `ADMIN_JZ`（保留账号 id/数据），旧 `ADMIN` 不再可登录；
  - 已存在 `ADMIN_JZ` → 每次启动重写其固定 Z 手势 hash/salt，确保 Z 有效。
- **固定 Z 手势**：`[1, 2, 3, 5, 7, 8, 9]`（点阵 1-2-3-5-7-8-9）；不能从界面修改，也不能用邮箱 OTP 重置。
- **登录**：landing →「登录」→ 账号 `ADMIN_JZ` → 画一次 Z 手势 → 自动进入「管理员验证」页输入 `ADMIN_TOKEN` → 成功后进入应用/管理台。**没有首次设置手势流程**；`admin_setup_available` 恒 false；旧 `first-gesture` 路由已删除。
- **`ADMIN_TOKEN`**：env `ADMIN_TOKEN`（兼容 `ITALK_ADMIN_TOKEN`）；未配置时管理员无法登录（正确手势也返回 `503 ADMIN_TOKEN_UNCONFIGURED`）；本地实际值只写在本机 `.env`，文档不记录；`scripts/local_admin.py status` 只显示已配置/未配置。
- 本地辅助（`prototype-py/scripts/local_admin.py`，在 `prototype-py/` 运行）：`status`、`seed`、`reset-gesture`（重写固定 Z，**不是清空**）、`reset-guest`（清空游客记录与 IP 桶）。
- **生产**：`ITALK_ENV=production` 时本地 seed/ADMIN_JZ 后门强制关闭；`ITALK_ALLOW_TEST_MODE` 与 `/test` 也强制关闭。规划中的 `ITALK_ADMIN_EMAIL` 邮箱验证码开通管理员**尚未实现**（第 15 节）。
- 管理员不可被停用；管理员操作与二步验证事件均落 `audit_events`（不记 token、邮箱、手势、验证码）。

### 12.2 `/admin` 管理台

`GET /admin` 返回 `static/admin.html`（配套 `static/admin.css`、`static/admin.js`；当前仅管理员活动会话可看到数据）。页面通过管理员会话调用 11.4 的 API，提供以下功能（界面规范见 [design.md](./design.md) 第 3.4 节）：

1. **试用名额卡**：展示 `seats_taken / 20`、剩余席位与占用进度条；「开放报名」开关（`signup_open`；满席时禁用并提示先释放席位）；待审核数与当前邀请码过期时间。
2. **邀请码卡**：填写有效天数（**前端限制 1–365 的整数，留空 = 永不过期**；后端本身接受任意正整数或空值）后生成/轮换；确认后旧码立即失效；新码明文只在本次页面显示并可一键复制，刷新/离开后不回显；已有邀请码不会明文回显。
3. **待审核队列**：按提交时间从早到晚列出 `pending_review` 账号（邮箱、用户名、提交时间、席位），支持「通过」（approve）与「拒绝」（reject）。
4. **账号列表**：可横向滚动表格，展示账号/邮箱、角色、状态、席位、flags（`shared_ip`、`device_reused_history`、`local_admin` 等）、创建时间、最近登录；支持通过/拒绝/停用/启用/撤销会话（管理员不可停用/启用；当前登录账号只显示标记）。
5. **今日用量卡**：统计日（Asia/Shanghai）、`analyses_started`、`analyses_completed`、完成率、`model_calls`、`prompt_tokens`、`completion_tokens`。每日预算/个人上限的具体数值不在响应中，需对照 env；预算不能在页面修改。
6. **交互与状态**：所有写操作先 `confirm`、成功后刷新 overview 并显示绿色 flash；失败显示红色 error；页面不自动轮询，需手动「刷新数据」；未登录/待审核/非管理员/停用/加载失败分别展示拒绝态或错误态，不渲染管理数据；当前登录账号自身的操作按钮被替换为标记，且管理员不可被停用。

### 12.3 管理 API 响应示例（节选）

```json
// GET /api/admin/overview
{
  "trial": {"seat_limit": 20, "seats_taken": 3, "seats_remaining": 17,
            "signup_open": true, "invite_expires_at": "2027-01-03T05:00:00",
            "guest_available": true},
  "accounts": [
    {"id": "…", "email": "a@example.com", "username": null, "role": "user",
     "status": "active", "flags": {}, "created_at": "…", "last_login_at": "…", "seat_no": 1}
  ],
  "seats": [{"seat_no": 1, "account_id": "…", "assigned_at": "…", "email": "…",
             "status": "active", "role": "user"}, "…（共 20 席）"],
  "pending_count": 0,
  "usage_today": {"day": "2026-12-27", "analyses_started": 4, "analyses_completed": 4,
                  "model_calls": 9, "prompt_tokens": 0, "completion_tokens": 0, "updated_at": "…"},
  "invite_expires_at": "2027-01-03T05:00:00"
}
```

---

## 13. 配置项（环境变量）

> 以下名称与默认值均以 `prototype-py/app/*.py` 实际读取为准；`.env.example` 已加入本地开发模板（由 lead 维护）。**密钥只写变量名，不写真实值**。本地 `.env` 的 `ITALK_*` 默认用于本地开发，生产必须替换为长随机串并关闭测试/回显/本地管理员后门。

### 13.1 用户系统与安全

| 变量 | 代码默认 | 说明 |
| :--- | :--- | :--- |
| `ITALK_SECRET_KEY` | 无（回退见右） | HMAC 主密钥：设备哈希、邀请码摘要、OTP 摘要、登录守卫未知标识 HMAC、管理员 `admin_challenge` 签名等；未设置时回退 `ITALK_GESTURE_PEPPER`，再回退本地开发常量。**生产必须设置长随机值** |
| `ITALK_GESTURE_PEPPER` | 无（回退 `ITALK_SECRET_KEY`） | 手势 PBKDF2 的 pepper（与 per-account salt 拼接后参与派生）；**生产必须设置** |
| `ITALK_IP_HASH_SECRET` | 无（回退 `ITALK_SECRET_KEY`） | IP 哈希/审计 IP 的 HMAC 密钥；**生产必须设置** |
| `ITALK_PUBLIC_ORIGIN` | 空串 | 对外来源（如 `http://127.0.0.1:8765` / `https://italk.junnianzheng.cc`）：用于 CSRF Origin 白名单与 `ITALK_COOKIE_SECURE` 缺省判断 |
| `ITALK_COOKIE_SECURE` | 未设置 | `1/0`；显式控制 Cookie 的 `Secure`；未设置时 `ITALK_PUBLIC_ORIGIN` 以 `https://` 开头则为安全 Cookie；`ITALK_ENV=production` 时强制 `Secure`（覆盖此值） |
| `ITALK_ENV` | 空串（`.env.example` 本地值 `local`） | 设为 `production` 时**强制**关闭测试模式、`/test`、沙盒头部、本地 ADMIN_JZ seed/后门与 dev OTP 回显，并强制 Cookie `Secure`（即使 `ITALK_COOKIE_SECURE=0`）；生产务必设置 |
| `ITALK_ALLOW_TEST_MODE` | `0` | 本地测试模式总开关（`.env.example` 本地值 `1`）；关闭后 `/test`、`/api/test/*` 与沙盒头部均不可用；`ITALK_ENV=production` 时强制不可用 |
| `ITALK_DEV_ECHO_OTP` | `0` | 同时要求 `ITALK_ALLOW_TEST_MODE=1` 才生效：验证码直接放在响应 `dev_code` 中，不发送邮件；仅限本地开发；`ITALK_ENV=production` 时强制关闭 |
| `ITALK_LOCAL_ADMIN_BOOTSTRAP` | `0` | 本地 ADMIN_JZ 自动 seed / 旧 `ADMIN` 就地迁移 / 固定 Z 手势每次启动重写（`.env.example` 本地值 `1`）；**不是首次设置接口**（该接口已删除）；`ITALK_ENV=production` 时强制关闭 |
| `ADMIN_TOKEN`（兼容 `ITALK_ADMIN_TOKEN`） | 无 | 管理员二步验证 token（`ADMIN_TOKEN` 优先）；`.env.example` 已提供占位 `change-me-…`；本地实际值只写在本机 `.env`、**文档不记录**；未配置时管理员登录/验证返回 `503 ADMIN_TOKEN_UNCONFIGURED`；比较使用常量时间；生产必须使用长随机值并妥善保管 |
| `ITALK_SESSION_TTL_DAYS` | `30`（最小 1） | 会话有效期与 Cookie `max_age` 天数 |
| `ITALK_REVIEW_ON_SHARED_IP` | `1` | `1` 时同 IP 24h 第 2 个注册进入 `pending_review`；`0` 时仅记 `shared_ip` 标记不拦截 |
| `ITALK_GUEST_MAX_PER_IP_DAY` | `5`（最小 1） | 每 IP 每日游客启动次数上限 |
| `ITALK_SMTP_HOST` | 空 | SMTP 兜底主机（未配置 Resend 且与 `ITALK_MAIL_FROM` 同时配置时启用） |
| `ITALK_SMTP_PORT` | `465` | `465` 走 SMTP SSL，其他端口尝试 STARTTLS |
| `ITALK_SMTP_USER` | 空 | SMTP 用户名（可空） |
| `ITALK_SMTP_PASSWORD` | 空 | SMTP 密码（可空） |
| `ITALK_MAIL_FROM` | 空 | 发件人地址（如 `iTALK <noreply@mail.italk.junnianzheng.cc>`）；与 `RESEND_API_KEY` 或 `ITALK_SMTP_HOST` 配合使用 |
| `RESEND_API_KEY` | 空 | **线上推荐**：Resend REST API 密钥（`POST https://api.resend.com/emails`，需含 `User-Agent` 头）；优先级高于 SMTP，低于非生产 `dev_echo` |
| `ITALK_DB_BACKEND` | 空（自动） | `sqlite` 强制本地 SQLite；`pg`/`postgres` 强制 EdgeOne PostgreSQL Data API；留空时检测到 `ITALK_PG_URL` + `ITALK_PG_SECRET_KEY` 自动切换 PG |
| `ITALK_PG_URL` / `ITALK_PG_SECRET_KEY` | 空 | 由 EdgeOne Makers 绑定数据库（前缀 `ITALK_PG`）自动注入；`pg_client.py` 自动兼容末尾是否带 `/rest/v1` |
| `ITALK_CLIP_STORAGE` | 空（自动） | `local` 存本地磁盘；`blob` 走 EdgeOne Blob 内部 Node 桥接（`cloud-functions/_internal/blob.js`）；留空时生产环境默认 `blob` |
| `ITALK_BLOB_BRIDGE_SECRET` | 空 | Python ↔ Node Blob 内部桥接共享密钥（`X-Internal-Blob-Secret`）；不匹配返回 404 |
| `ITALK_BLOB_BRIDGE_URL` | 空 | 可选，Blob 内部桥接基础地址；缺省回退至 `ITALK_PUBLIC_ORIGIN` |
| `ITALK_ADMIN_JZ_BOOTSTRAP` | `0` | 生产 opt-in 启用 `ADMIN_JZ` 固定 Z 手势 bootstrap；`ITALK_ENV=production` 下**必须同时配置**长度 ≥ 16 且非 `change-me` 开头的强随机 `ADMIN_TOKEN` |
| `ITALK_TEST_MODE` | `0` | 测试台前端默认入口（仅当测试模式被允许且非 production）；`.env.example` 已列（`ITALK_TEST_MODE=0`） |
| `ITALK_LOCAL_AUTO_LOGIN` | `0` | 本地沙盒便捷开关（**仅本地 SQLite**）：`1` 时跳过登录门直接以 `test-sandbox-user` 进入主界面；显式退出后回 landing 并显示「进入本地沙盒」（`/api/auth/local-auto-login` 重入）。`ITALK_ENV=production`、`ITALK_ALLOW_TEST_MODE=0` 或 PG 后端任一命中时强制无效；`.env.example` 已列（`ITALK_LOCAL_AUTO_LOGIN=0`） |
| `ITALK_LOCAL_SANDBOX_ADMIN` | `0` | 本地沙盒管理员（**仅本地 SQLite**）：`1` 时虚拟沙盒 `test-sandbox-user` 具备 `role=admin`（`local_sandbox_admin` 标记），可直接打开 `/admin` 与调用 `/api/admin/*`；不写 `accounts`、不占席位。护栏同 `ITALK_LOCAL_AUTO_LOGIN`；`.env.example` 已列（`ITALK_LOCAL_SANDBOX_ADMIN=0`） |

### 13.2 模型并发与预算

| 变量 | 代码默认 | 说明 |
| :--- | :--- | :--- |
| `ITALK_LLM_CONCURRENCY` | `2`（最小 1） | 全局 LLM 并发槽数量；`init_db` 预置并随调用补齐 `llm_slots` 行 |
| `ITALK_LLM_WAIT_MAX_S` | `20`（秒，浮点） | 无空闲槽时最长排队等待；超时 `429 LLM_BUSY` + `Retry-After: 10` |
| `ITALK_LLM_SLOT_TTL_S` | `120`（最小 5） | 槽位租约 TTL；进程异常退出后槽位到期自动可抢占（`.env.example` 已列） |
| `ITALK_LLM_THINKING_OFF` | `1` | 默认向 OMNI/TEXT 传递 `thinking: {"type": "disabled"}` 以关闭推理链、降低端到端延时；设 `0` 可回滚（`.env.example` 已列） |
| `ITALK_ANALYSIS_TIMEOUT_S` | `100`（最小 5） | 两个 analyze 入口的整请求超时预算（`asyncio.wait_for`）；超时 504 并释放 claim/槽位（`.env.example` 已列） |
| `ITALK_STEPFUN_TOTAL_TIMEOUT_S` | `30`（秒，>0） | StepFun 单次尝试的总预算（connect+上传+推理）；超时即进入 OMNI 回退/分片重试，避免分阶段超时叠加（`.env.example` 已列） |
| `ITALK_OMNI_FULL_FALLBACK_MAX_S` | `34`（秒，>0） | 实战音频超过该时长时，StepFun 失败后跳过整段 OMNI base64 上传，直接走停顿分片 OMNI（`.env.example` 已列） |
| `ITALK_OMNI_CHUNK_TOTAL_TIMEOUT_S` | `30`（秒，>0） | 单个 OMNI 分片调用的总预算（connect+上传+推理）；超时该 chunk 返回 `error` 并记录分阶段诊断（`.env.example` 已列） |
| `ITALK_DAILY_ANALYSIS_BUDGET` | `60` | 全局每日分析次数预算（Asia/Shanghai）；`<= 0` 等价于紧急停机，所有分析返回 503 |
| `ITALK_USER_DAILY_ANALYSES` | `8` | 每账号每日分析许可上限（Asia/Shanghai） |
| `ITALK_MAX_ACTIVE_ATTEMPTS` | `8`（最小 1） | 全局未过期 attempt 上限；达到后 `practice/start` → `409 ATTEMPT_BUSY` |
| `ITALK_ATTEMPT_TTL_S` | `900`（秒，最小 30） | attempt 有效期（15 分钟） |

### 13.3 既有配置（不变）

模型密钥与端点（`ASR_*`、`OMNI_*`、`TEXT_*`）仍只通过根目录 `model_selection.py` 读取 `.env`，详见 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md) 第 2.1 节与 `.env.example`；本轮未改动模型配置源。`ITALK_TTS_*` 为测试台语音合成路径的临时环境变量，不变。

---

## 14. 本地测试与验收步骤

> 环境：`prototype-py/` 下使用 `uv` 管理 Python 3.11。若本机沙箱无法使用 `uv`，可改用 `prototype-py/.venv/bin/python -m uvicorn ...`（等价）。以下步骤不包含任何真实密钥。

### 14.1 准备

```powershell
# 在仓库根目录
Copy-Item .env.example .env          # 若已有 .env，确认包含以下本地开关
# .env 需含（本地开发）：
# ITALK_ALLOW_TEST_MODE=1
# ITALK_DEV_ECHO_OTP=1
# ITALK_LOCAL_ADMIN_BOOTSTRAP=1
# ITALK_SECRET_KEY / ITALK_GESTURE_PEPPER / ITALK_IP_HASH_SECRET 填本地随机串
# ADMIN_TOKEN=<本机管理员二步 token，别写进文档/提交；.env.example 有占位>
# ITALK_PUBLIC_ORIGIN=http://127.0.0.1:8765
# ITALK_COOKIE_SECURE=0

# 启动（不强制 --reload）
cd prototype-py
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

- 浏览器访问 `http://127.0.0.1:8765`。首次启动会创建 `prototype-py/data/italk.db`、预置 20 席、初始化 `trial_config(signup_open=0)` 与 `llm_slots`；在 `ITALK_LOCAL_ADMIN_BOOTSTRAP=1` 时创建/迁移 `ADMIN_JZ` 并写入固定 Z 手势。
- 旧库升级：现存 `profiles` / `practice_sessions` 等不受影响，新表自动 `CREATE TABLE IF NOT EXISTS`（含 `login_guards`）；旧 `ADMIN` 管理员在启动时就地迁移为 `ADMIN_JZ`；`local-mvp-user` 的历史数据仍在，但需通过账号登录后才会使用各自 UUID 的 profile。
- 本地 ADMIN_JZ 辅助（可选，在 `prototype-py/` 下）：`uv run python scripts/local_admin.py status|seed|reset-gesture|reset-guest`（`status` 只显示 ADMIN_TOKEN 已配置/未配置，不打印值）。

### 14.2 ADMIN_JZ 两步登录（无首次设置流程）

1. 打开 `http://127.0.0.1:8765` → landing（仅品牌 +「登录 / 注册 / 游客」）→ 点「登录」。
2. 账号输入 `ADMIN_JZ` → 画一次**固定 Z 字形手势**（依次 `1→2→3→5→7→8→9`；画完自动提交）→ 进入「管理员验证」页。
3. 输入本机 `.env` 中的 `ADMIN_TOKEN` →「验证」（或 Enter）→ 成功后进入应用；「我的 → 账号」出现「打开管理台 ↗」，可进入 `/admin`。
4. 若 `.env` 未配置 `ADMIN_TOKEN`：正确手势也会返回 `503 ADMIN_TOKEN_UNCONFIGURED`（页面提示管理员二步验证尚未配置），需补配后重启。若提示验证失效（`ADMIN_CHALLENGE_INVALID`）：回登录页重新画 Z。若 token 连错 2 次：与手势共用 2 次/60 秒锁，按倒计时等待后重试。
5. 忘记/重置管理员手势：运行 `scripts/local_admin.py reset-gesture`，会把 `ADMIN_JZ` 的手势重新写成固定 Z（**不是清空、不存在首次设置**）；旧 `ADMIN` 用户名已不可登录，启动时已迁移为 `ADMIN_JZ`。管理员账号不能用邮箱 OTP 重置手势。

### 14.3 生成邀请码并开放报名

1. 以 `ADMIN_JZ` 两步登录后进入 `/admin` →「生成 / 轮换邀请码」→ 复制形如 `ITALK-xxxxxxxxxxxx` 的明文（**只显示一次**）。
2. 可选：设置过期天数（例如 7 天）；确认报名开关打开。默认新库 `signup_open=0`，必须先点轮换（或开启报名）才能注册。
3. 用另一个浏览器/隐身窗口（避免沿用已注册设备的 `italk_device`）打开 landing → 点「注册」（或使用带 `?invite=` 的链接直达注册页）。

### 14.4 注册（dev OTP 回显）

1. 在注册页输入邀请码 + 邮箱 → 请求验证码；在开发回显模式下接口响应会带 `dev_code`，页面直接提示 6 位验证码（真实 SMTP 模式下则查收邮件）。
2. 连画两次一致的手势 → 提交。成功即登录并进入首页；若与同 IP 24 小时内已有注册，账号会进入“审核中”，需 `ADMIN_JZ` 在 `/admin` 通过后才能使用。
3. API 级快速验证（可选，`-c` 保存 Cookie；`<...>` 替换为本机实际值，**不要把真实 `ADMIN_TOKEN` 写进文档或提交**）：

```bash
BASE=http://127.0.0.1:8765
# 1) 会话 + 设备 Cookie
curl -s -c /tmp/italk.cookies "$BASE/api/auth/session"
# 2) 管理员第一步：ADMIN_JZ + 固定 Z 手势 -> 返回 admin_challenge（不设会话 Cookie）
curl -s -b /tmp/italk.cookies -c /tmp/italk.cookies -H 'Content-Type: application/json' \
  -d '{"identifier":"ADMIN_JZ","gesture":[1,2,3,5,7,8,9]}' "$BASE/api/auth/login"
# 3) 管理员第二步：用上一步 challenge + 本机 .env 的 ADMIN_TOKEN 换会话
curl -s -b /tmp/italk.cookies -c /tmp/italk.cookies -H 'Content-Type: application/json' \
  -d '{"challenge":"<admin_challenge>","token":"<ADMIN_TOKEN>"}' "$BASE/api/auth/admin/verify-token"
# 4) 轮换邀请码（响应中的 invite_code 只返回一次）
curl -s -b /tmp/italk.cookies -c /tmp/italk.cookies -H 'Content-Type: application/json' \
  -d '{"expires_in_days":7}' "$BASE/api/admin/invite/rotate"
# 5) 用另一份 Cookie 罐走注册（邀请码替换为上一步返回值）
curl -s -c /tmp/italk2.cookies "$BASE/api/auth/session"
curl -s -b /tmp/italk2.cookies -c /tmp/italk2.cookies -H 'Content-Type: application/json' \
  -d '{"email":"trial@example.com","invite_code":"ITALK-替换为实际邀请码"}' \
  "$BASE/api/auth/signup/request-code"        # 取响应里的 dev_code
curl -s -b /tmp/italk2.cookies -c /tmp/italk2.cookies -H 'Content-Type: application/json' \
  -d '{"email":"trial@example.com","invite_code":"ITALK-替换为实际邀请码","code":"替换为dev_code","gesture":[2,4,6,8,9]}' \
  "$BASE/api/auth/signup/verify"
```

### 14.5 游客流程

1. 打开 landing（未登录）→ 点「游客」（无需先看可用性；按钮始终存在；`/api/guest/status` 用于状态提示）。若设备已用过，landing 下方显示「本次游客试玩已使用，注册或登录后继续练习。」；`/api/guest/start` 返回 `429` 时也在该行提示。
2. 30 秒热身 + 90 秒实战：期间不发起任何分析/上传请求；90 秒结束后本地回放刚录的音频；结束按钮为「注册」与「返回首页」（回 landing）。
3. 刷新/再次进入 → landing 点「游客」会提示已使用；换浏览器（或清除 Cookie）可再次体验（已知边界）；同一 IP 每日默认 5 次启动上限。可用 `scripts/local_admin.py reset-guest` 清本地游客记录与 IP 桶重测。
4. 验证后台无练习数据：`practice_sessions` 不增加、`profiles` 不新增；`guest_trials` 新增一行 `device_hash`（与 `italk_device` Cookie 的哈希一致）。当前前端不调用 `/api/guest/complete`，因此 `completed_at` 为 `NULL`；如需验证该接口，可手工 `POST /api/guest/complete`。

### 14.6 登录锁、管理员二步与模型护栏回归（本地）

- **登录锁**：同一账号连续输错 2 次手势 → 第 1 次 `401 LOGIN_FAILED`，第 2 次 `429 LOGIN_LOCKED` + `Retry-After: 60`；锁定期内正确手势也 `429 LOGIN_LOCKED`；60 秒后重新画手势可登录；成功登录清空守卫。未知邮箱同样 2 次/60 秒锁定（`ident:<HMAC>`）；普通用户用邮箱 OTP 重置成功会解除锁；管理员账号不能用邮箱 OTP 重置。
- **管理员二步**：`ADMIN_JZ` + Z 正确手势返回 `200 {ok:true, requires_admin_token:true, admin_challenge, identifier:"ADMIN_JZ"}` 且**不设置 `italk_session`**；错误 token 第 1 次 `401 ADMIN_TOKEN_INVALID`、第 2 次 `429 LOGIN_LOCKED`（与手势共用守卫）；篡改/过期 challenge → `400 ADMIN_CHALLENGE_INVALID`；不配置 `ADMIN_TOKEN` → `503 ADMIN_TOKEN_UNCONFIGURED`；旧 `POST /api/auth/admin/first-gesture` → 404；旧 `ADMIN` 用户名不可登录。
- 把 `.env` 的 `ITALK_DAILY_ANALYSIS_BUDGET=0` 重启后提交一次分析 → 应返回 `503 DAILY_BUDGET_EXHAUSTED`；恢复后正常。
- 将 `ITALK_LLM_CONCURRENCY=1`、`ITALK_LLM_WAIT_MAX_S=1` 并同时发起两路分析 → 后到者 `429 LLM_BUSY`；重试成功。
- 缺少/重复 `attempt_id`、重复提交同一 step、未完成 warmup 直接提交 practice → 应分别得到 `ATTEMPT_REQUIRED / ATTEMPT_INVALID`、`ATTEMPT_ALREADY_CLAIMED`、`WARMUP_REQUIRED`。
- 同一账号每日分析超过 `ITALK_USER_DAILY_ANALYSES` → `429 USER_DAILY_LIMIT`。
- 游客重复启动 → `409 GUEST_USED`；修改 `ITALK_GUEST_MAX_PER_IP_DAY=1` 后第二个设备/IP 启动 → `429 RATE_LIMITED`。
- 将 `ITALK_ANALYSIS_TIMEOUT_S` 调到 5 并用慢模型/网络或阻塞方式触发 → 分析返回 `504 {"detail":"本次分析超时了，请稍后重试；本次分析凭证已释放，不会重复扣减能量。"}`（无 `code`）；同一 `attempt_id` 重试可成功，且槽位已释放；能量不退回。

### 14.7 自动化测试

- 标准命令：`cd prototype-py && uv run pytest`（沙箱不可用 `uv` 时用 `.venv/bin/python -m pytest`）。
- 测试环境基线见 `prototype-py/tests/conftest.py`（`ITALK_ENV=test`、`ITALK_ALLOW_TEST_MODE=1`、`ITALK_DEV_ECHO_OTP=1`、`ITALK_LOCAL_ADMIN_BOOTSTRAP=0`、`ADMIN_TOKEN=qa-admin-token`、`ITALK_ADMIN_TOKEN=""`、测试密钥、放大限额默认值，逐测试 `monkeypatch` 复位）。
- 实际通过用例数、耗时与浏览器回归结论见第 16 节与 [CHANGELOG.md](./CHANGELOG.md) 本轮条目的 `Verified`；**pytest 自动化、隔离接口冒烟、手工/浏览器回归三类证据分开记录**，浏览器证据不计入仓库自动化覆盖。本轮（2026-12-27 切片播放修复 + 断连恢复/ASR 修复）本地独立复跑：**`84 passed, 1 warning in 22.33s`**（`cd prototype-py && .venv/bin/python -m pytest -q`，无 skip/xfail）。新增切片播放修复覆盖：本地 MP3/WAV Range `206/416`、Python Blob 回退 Range、Node handler 禁用 `.or()`/强一致/依赖 pin 源码约束、`scripts/test_clip_handler.mjs` 零依赖 Node 契约测试（17 项通过，含归属/206/416/401/404/HEAD）；Headless Chrome 159 验证真实 `lamejs` MP3 切片 13.716s 可播放/seek（非仓库自动化）。原有覆盖：`GET /api/analysis/result` 恢复与 owner 隔离、`done` 重放 `X-Analysis-Replay`、`409 ANALYSIS_RUNNING`、过期 running、超时标记 `TIMEOUT_504`、PG `analysis_results` 往返；StepFun 长/短音频回退分流、总预算、失败 net 分阶段与 `_PhaseTimer.finalize_open`；分片 OMNI 总预算/net；MP3 整段 OMNI 格式；`skip_full_omni` 强制分片与单 chunk 强制二分；`edgeone.json` 当前 schema；`test_attempt_guard...` 的重复提交断言改为「返回已存结果且不重复调用模型」。**真实浏览器断网恢复、真实 504 UI、Safari/WebKit 与 EdgeOne 线上部署复验仍未在仓库自动化内**（见 16.4/16.6）。

---

## 15. 后续阶段（代码与 SQL 迁移已就绪，待控制台部署验证）：EdgeOne Makers + PostgreSQL + Resend + Blob

> **当前状态（2026-12-27）**：已完成 PostgreSQL SQL 迁移（`migrations/001_init_pg.sql`、`002_rpc_functions.sql` 及增量 `003_analysis_logs.sql` / `004_asr_engine_setting.sql` / `005_analysis_results.sql`）、Python HTTPS Data API 适配层（`pg_client.py` / `pg_db.py` / `pg_auth.py` / `pg_llm_guard.py`）、Resend REST API 邮件（`mailer.py`）、EdgeOne Blob 混合函数（`storage.py` + `cloud-functions/_internal/blob.js` + `cloud-functions/api/clips/[filename].js`）、Python 3.10 ASGI 入口（`cloud-functions/api/[[default]].py`）、静态构建脚本（`scripts/build_edgeone.mjs`）及 `POST /api/admin/diagnostics` 探针。**本轮将 `edgeone.json` 地域字段改为当前 schema 的 `cloudFunctions.regions.overseas`（原根级 `overseasRegions` 无效；`maxDuration:120` 原本已合法），并新增 `analysis_results` 断连恢复。2026-12-27 另修复线上切片播放器 `0:00/0:00`：EdgeOne Node 路由归属校验不再调用 `@edgeone/makers-pg@0.0.2` 不存在的 `.or()`（改两次 `.in()` 并行查询），Blob 读取改 `consistency:"strong"`，Node/Python Blob 回退/本地统一支持单段 Range 206/416；已随 `d8cc21a` 推送并完成 EdgeOne 重新部署（未登录 `HEAD /api/clips/*` 由 405 变为 401 确认新 Node 路由生效）；真实反馈页与 iPhone Safari 仍待复验。**

| 能力 | 当前（本地原型） | 目标（EdgeOne 线上，代码已就绪） | 迁移要点 / 风险 |
| :--- | :--- | :--- | :--- |
| 运行时 | 本地 FastAPI + Uvicorn（Python 3.11） | **EdgeOne Makers Cloud Functions（Python 3.10 ASGI + Node 函数）** | `cloud-functions/api/[[default]].py` + 根目录 `requirements.txt`（已避开 Python 3.11+ 特性）；`edgeone.json` 采用当前官方 schema：`cloudFunctions.maxDuration = 120` + `cloudFunctions.regions.overseas = ["ap-singapore"]`（旧 `python.maxDuration`/`overseasRegions` 兼容但弃用；根级 `overseasRegions` 非法）；改完重新部署，用 `curl` + 真机 Safari 对照一条 >60s 请求判断 60s 断连来源 |
| 数据库 | SQLite（`prototype-py/data/italk.db`） | **EdgeOne Makers PostgreSQL（`ap-singapore`，HTTPS Data API + RPC + RLS）** | 20 张表全量映射并全开 RLS（含 `analysis_logs` / `analysis_results`）；16 个原子操作已封装为 `plpgsql` `SECURITY DEFINER` 函数；`ITALK_DB_BACKEND=pg` 自动切换；待 SQL Editor 执行（含增量 005）与并发抢席实测 |
| 邮件 | 本地 dev echo + SMTP | **Resend REST API（`mail.italk.junnianzheng.cc`）** | `POST https://api.resend.com/emails` + `User-Agent: iTALK/1.0`；生产强制关闭 `dev_echo`；免费额度 3,000 封/月、100 封/天 |
| 音频切片 | 本地磁盘 `prototype-py/data/clips/` + `/api/clips/{file}` | **EdgeOne Blob（`@edgeone/pages-blob`）** | 写入经 `_internal/blob.js`（校验 `X-Internal-Blob-Secret`）；读取经 `api/clips/[filename].js`（`@edgeone/makers-pg` 鉴权后直出：`.in()` 双查询归属、`consistency:"strong"`、单段 Range 206/416 + `onRequestHead`）；Python `/api/clips` 回退同样支持 Range/强一致读取；KV 不可用零影响 |
| 管理员 | 本地 `ITALK_LOCAL_ADMIN_BOOTSTRAP=1` seed/迁移 `ADMIN_JZ` + `ADMIN_TOKEN` 二步 | **线上沿用 `ADMIN_JZ` 固定 Z + 强随机 `ADMIN_TOKEN`（`ITALK_ADMIN_JZ_BOOTSTRAP=1`）** | 生产继续强关 `ITALK_LOCAL_ADMIN_BOOTSTRAP`、测试模式、沙盒头与 dev OTP；仅在配置强随机 `ADMIN_TOKEN`（≥16 位非占位）且显式 `ITALK_ADMIN_JZ_BOOTSTRAP=1` 时生效 |
| 会话与 CSRF | SQLite `auth_sessions` + Cookie；Origin 校验 | 同语义迁移 | 多实例会共享 PG；Cookie 域/`ITALK_PUBLIC_ORIGIN`/HTTPS 安全属性需配置；限流表在多实例下仍原子 |
| 并发槽 | `llm_slots` 表 + 本地轮询 | 同语义迁移 | 云端多实例下用 PG 原子锁/租约；长模型调用需控制在函数超时内（后端已实现 100s `asyncio.wait_for` 超时；前端未用 `AbortController` 主动中止，按 504 后重试，**待补齐**） |
| 日预算/每用户限流 | `llm_usage_daily` + `rate_limits` / `analysis-day` | 同语义迁移 | 时区固定 Asia/Shanghai；周报 LLM 调用**待补齐**纳入 slot/预算 |
| 登录守卫/管理员二步 | `login_guards`（2 次/60 秒）+ 无状态 HMAC `admin_challenge`（5 分钟 TTL）+ env `ADMIN_TOKEN` | 同语义迁移 + 生产密钥管理 | `login_guards` 与 `rate_limits` 在多实例下需原子化；`ADMIN_TOKEN` 用生产长随机值；当前 `admin_challenge` 未一次性消费（有效期内可重放，但正确 token 仍必需），上线前可评估加 nonce 记录 |
| 回收/清理 | pending 24h 惰性清理；无过期会话/attempt/OTP/审计/过期登录守卫清理 | 云端定时任务 | 建议定时清理过期 `auth_sessions`、`practice_attempts`、`email_otps`、`rate_limits`、`login_guards`（过期锁下次检查时已删除）、`guest_trials`（保留期需产品确认）与审计留存 |
| 审计查询 | 只写不读 | 管理台审计视图 / 导出 | 需权限与脱敏（IP 已是 HMAC） |
| 手机号验证 | 未实现 | 预留升级 | 短信通道、手机号字段、验证码模板、与邮箱并存的找回/注册策略（见 7.8） |
| 请求超时 | **已实现**后端整请求 100s 超时（`ITALK_ANALYSIS_TIMEOUT_S`，504 + 释放 claim/槽位）；前端未用 `AbortController` 主动中止，但已加约 60s 断连后的结果轮询恢复（最长约 55s） | 与 EdgeOne 120s 函数上限对齐；按需补齐浏览器主动中止 | `edgeone.json` 当前 schema 为 `maxDuration=120` + `regions.overseas`，后端 100s 留 20s 余量；若 Safari/链路仍提前断连，`analysis_results` + `GET /api/analysis/result` 兜底；需关注模型请求取消后的连接清理与长尾占用 |
| 游客完成埋点 | `guest/complete` 接口存在但前端未调用 | 前端在 `practice_done` 时上报完成 | `completed_at` 目前仅测试/手工调用写入；不影响“已用”判断 |

**迁移前必须完成的验证**：PostgreSQL 上的并发抢席（唯一约束/锁）、attempt/槽/预算原子性、会话撤销一致性、限流窗口语义、邮件真实可达性、切片对象存储鉴权、`ITALK_ENV=production` 下后门关闭与 `ITALK_ALLOW_TEST_MODE=0`、真实域名 HTTPS Cookie 行为。**本轮新增上线项**：执行 `migrations/005_analysis_results.sql`；重新部署含当前 schema `edgeone.json` 的函数；用 `curl` 与手机 Safari 对照一条 >60s 的真实分析（`curl` 若 85s 返回 200 而 Safari 61s 断开，则确认是 WebKit 客户端超时；若两者都 60s 断，则查链路/网关）；在真实断网/杀客户端场景确认 `GET /api/analysis/result` 能取回 `done`、重试返回 `X-Analysis-Replay: 1`；核对 `/admin` 日志中 `SF失败(...)` 是否带 `tcp/tls/up/ttfb/rd` 分阶段耗时。

---

## 16. 验收标准与测试清单

> 状态说明：`[x]` = 本轮已由自动化断言、隔离临时库接口冒烟或浏览器回归覆盖（条目中标注 `pytest` / `冒烟` / `浏览器`）；`[ ]` = 尚未验证或仅代码审阅，需后续补验。
> **本轮验证证据（2026-12-27，约 60s 断连结果恢复 + 长音频 ASR 回退修复）**：
> - **自动化**：`cd prototype-py && PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q` → **`84 passed, 1 warning in 22.33s`**；无 skip/xfail；`npm run test:clip`（`scripts/test_clip_handler.mjs`）17 项通过。新增覆盖见 14.7 与 16.4（切片 Range 206/416/Blob 回退/Node handler 依赖约束/强一致读取 + 结果恢复端点/幂等重放/`ANALYSIS_RUNNING`/PG 往返/StepFun 长音频分流与总预算/分片总预算/MP3 格式/强制二分/`edgeone.json` 当前 schema/`_PhaseTimer.finalize_open`）。
> - **线上观测**：用户截图日志 `practice/M09` 22:44（85.0s 成功；SF `ReadTimeout 38273ms` → OMNI `WriteTimeout 21312ms` → `retry:chunked_omni` `+19.2s`），以及 22:41/22:32 warmup 的 StepFun 正常记录（2.8s/3.2s）。后端 85s 落库证明函数未在 60s 被杀死；60s 断连更可能来自 WebKit/Safari 客户端超时或链路（待 `curl`/真机对照），并确认长音频重复整段上传叠加了等待。
> - **未验/待复验**：真实浏览器断网恢复 UI、真实 504 UI、Safari/WebKit 的 Range 媒体播放（本轮仅 Headless Chrome 159 + 本地镜像验证）；切片播放修复已随 `d8cc21a` 推送并完成 EdgeOne 重新部署（2026-12-27 23:44 +08:00，`HEAD /api/clips/hi_test.mp3` 由 405 变为 401 确认新 Node 路由生效；无 Cookie GET 401、非法扩展名 404、`/api/health` 正常），但真实反馈页播放、线上登录态/PG 归属/Blob 强一致读取仍需真机复验；60s 断连来源对照、线上执行 `005_analysis_results.sql` 后 `GET /api/analysis/result` 往返仍在 16.4/16.6 与 CHANGELOG 标为待补，不计为通过。
>
> **历史验证证据（2026-12-27，UX v1.1）**：
> - **自动化**：`pytest` **56 passed, 0 failed, 1 warning**；QA 实测 `65.65s`、本文件作者独立复跑 `62.24s`（区间 `62.24–65.65s`）；**无 skip / xfail**。拆分：`test_mvp_e2e.py` 16 项（14 非 live + 2 项真实 OMNI/TEXT live 闭环通过）；`test_user_system.py` 40 项（33 个测试函数，其中匿名路由参数化 8 例；相对上轮 30 项新增 10 项）。
> - **接口冒烟（v1.1）**：隔离临时 SQLite 验证 ADMIN_JZ 二步、登录守卫、旧 ADMIN 迁移、管理员 OTP 禁用等（详见 16.7；非仓库自动化）。
> - **浏览器回归（v1.1，前端最终实测；非仓库自动化）**：前端在隔离副本（`/tmp/italk-ui-test`，独立 DB + 真实 Chrome；静态文件与项目 `static` 逐文件一致；测试 token 非 `.env` 真值）完成 landing、登录自动验证/记住邮箱/两次真实 60 秒倒计时、ADMIN_JZ+ADMIN_TOKEN 二步、注册深链/找回、游客从 landing 进出、会话过期回 landing、test-mode 登录后可用等；截图 `shots/v2-*.png`（未入库）。详见 16.9；最终未验项见 16.6/16.9。证据同步在 [CHANGELOG.md](./CHANGELOG.md) `[0.2.1]` 的 `Verified`。
> - **QA 备注**：60 秒锁到期的用例通过 SQL 将 `locked_until` 置于过去模拟（**未真实 sleep 60 秒**）；真实 SMTP、真实浏览器 UI、EdgeOne 部署不在 pytest 覆盖内。

### 16.1 角色、邀请与注册

- [x] 未登录访问 `GET /api/bootstrap` → 401 `AUTH_REQUIRED`；`/api/auth/session` → 200 且 `authenticated:false`、`admin_setup_available:false`。（pytest + 冒烟）
- [x] 新库默认 `signup_open=false`、20 席全空；未生成邀请码时注册 → `SIGNUP_CLOSED`。（pytest + 冒烟）
- [x] ADMIN_JZ 轮换邀请码后明文仅返回一次，DB 仅存摘要（`invite_code_hash != 明文`）；轮换后旧码 → `INVITE_INVALID`；过期 → `INVITE_EXPIRED`。（冒烟，上轮）
- [x] 注册验证码：6 位、10 分钟、一次性、最多 5 次尝试、错误 5 次后正确码也 `OTP_TOO_MANY`、过期 `OTP_EXPIRED`、60 秒重发冷却 `RATE_LIMITED`。（pytest + 冒烟）
- [ ] 注册/找回 OTP 的“同邮箱 5 次/小时、同 IP 10 次/小时、重置验证 15 次/10 分钟、登录 IP 30 次/15 分钟”限流值：代码已实现并有对应桶，但本轮没有逐一触发的自动化断言。
- [x] 邮箱规范化：大小写、`+tag`、Gmail 去点均归一到同一 `email_canonical`；重复注册 `EMAIL_TAKEN`；一次性邮箱 `DISPOSABLE_EMAIL`。（pytest）
- [x] 同设备 Cookie 第二次注册 → `DEVICE_USED`；管理员停用后同设备可再注册且带 `device_reused_history`。（pytest + 冒烟，上轮）
- [x] 同 IP 24h 第 2 个注册 → `pending_review` 且占席；管理员 approve 后 `active`；reject 后 `disabled` 并释放席位 + 撤销会话；24h 超时惰性释放。（pytest + 冒烟）
- [x] 注册成功原子性：邮箱/设备冲突、席位满、OTP 错误均不产生半成品账号/占席；20 席满后 `SEAT_FULL`；并发注册不超 20 席。（pytest）
- [x] **v1.1 浏览器（前端最终实测）**：landing「注册」进入；`?invite=` 开放时直达注册并预填、关闭/满额时回 landing 且点「注册」仍预填；关闭提示最小版（满额「本轮名额已满，暂无法注册。」/未开放「本轮暂未开放报名，请稍后再试。」，输入与手势盘禁用）；注册成功保存邮箱；忘记手势 G1→G2 重置成功、旧手势 401、新手势可登录。（本轮页面结构 + recall 行为；截图 `shots/v2-*.png`，未入库）
- [ ] 注册页「两次手势不一致 / 弱手势 400 内联」与待审核页 8 秒自动轮询未在本轮最终清单单独重述/重等（上一轮 Playwright 已验证该逻辑；本轮组件与后端未变）；待审核页审批后进应用、退出重登仍回审核中沿用上一轮证据。

### 16.2 手势、登录与会话

- [x] 手势 4–9 点、不重复；少于 4 点/重复点/非法字符 → `GESTURE_INVALID`；12 个弱图案 → `GESTURE_WEAK`（注册/找回路径）。（pytest + 冒烟）
- [x] 存储为 PBKDF2-HMAC-SHA256 200k + per-account 16 字节 salt + `ITALK_GESTURE_PEPPER`（按参数复算一致）；DB 不出现明文手势；重置会生成新 salt 并使旧手势失效。（冒烟 + pytest）
- [x] **登录守卫 2 次/60 秒**：第 1 次错误手势 → `401 LOGIN_FAILED`；第 2 次 → `429 LOGIN_LOCKED` + `Retry-After`；锁定期正确手势也 429；成功登录清空 `acct:<id>` 守卫；未知标识（`ident:<HMAC>`）与已注册账号同样 2 次/60 秒锁定；旧 5 次/15 分钟与 `GESTURE_LOCKED` 已废止；登录 IP 30 次/15 分钟辅助桶保留。（pytest + 冒烟；**60 秒到期由 SQL 置 `locked_until` 模拟，未真实 sleep 60 秒**）
- [x] 普通用户忘记手势：未知邮箱响应与已知一致；OTP 重置成功后旧会话全部失效、旧手势失效、新会话建立；重置清空登录守卫；锁定期间用 OTP 重置后可登录。（pytest）
- [x] **管理员禁用邮箱 OTP 重置**：`request-code` 对 admin 不发码（无 `dev_code`）；`verify-code` 统一 `400 OTP_INVALID` 且不修改固定 Z 手势。（pytest + 冒烟）
- [x] **ADMIN_JZ 两步登录**：`ADMIN_JZ` + 固定 Z（`[1,2,3,5,7,8,9]`）→ `200 {ok:true, requires_admin_token:true, admin_challenge, identifier:"ADMIN_JZ"}`，**不建会话、不设 `italk_session`**；`POST /api/auth/admin/verify-token` 成功后建会话（`is_admin:true`、`admin_setup_available:false`）；错 token 第 1 次 `401 ADMIN_TOKEN_INVALID`、第 2 次 `429 LOGIN_LOCKED`（与手势共用 `acct:<admin_id>` 守卫）；challenge 篡改/过期 → `400 ADMIN_CHALLENGE_INVALID`；`ADMIN_TOKEN` 未配置 → `503 ADMIN_TOKEN_UNCONFIGURED`；`ITALK_ADMIN_TOKEN` 回退可用；审计 `admin_2fa_challenge` / `admin_2fa_success` / `admin_token_fail`。（pytest + 冒烟）
- [x] **ADMIN_JZ 启动 seed/迁移**：新库启动创建 ADMIN_JZ（审计 `local_admin_bootstrap`）；旧 `ADMIN` 就地迁移为 `ADMIN_JZ`（审计 `local_admin_migrated`）且旧用户名不可登录；重复启动重写固定 Z hash（审计 `local_admin_gesture_refresh`）；每次启动校验 Z 可登录。（pytest + 冒烟）
- [x] 旧 `POST /api/auth/admin/first-gesture` → 404；`admin_setup_available` 在 session 与登录成功响应中恒为 `false`。（pytest + 冒烟）
- [x] 禁用账号登录 → `ACCOUNT_DISABLED`；`pending_review` 可登录但业务接口 → `PENDING_REVIEW`。（pytest + 冒烟）
- [x] 登出撤销当前会话并清 Cookie；`revoke-sessions` 撤销该账号全部会话；`disable`/`reject` 后旧会话失效；管理员 2FA 成功与普通成功登录均清守卫。（pytest）
- [x] 会话 Cookie 为 `HttpOnly; SameSite=Lax`（30 天）；设备 Cookie `HttpOnly; SameSite=Lax`（180 天）；`ITALK_ENV=production` 强制 `Secure`；production 下本地 ADMIN_JZ seed、dev echo、测试模式、沙盒头均不可用。（冒烟，上轮；本轮后门逻辑已改 ADMIN_JZ，测试仍覆盖 production 关闭）
- [x] 跨站 `Origin` 的写请求 → `403 BAD_ORIGIN`；同源放行；安全响应头存在；`/docs`、`/redoc`、`/openapi.json` 为 404。（冒烟，上轮）
- [x] 手势盘（组件）三种输入路径（鼠标拖动、CDP 触屏拖动、键盘 `1–9` + Enter）、中点规则、不足 4 点抖动、重画、429 锁定 detail：上一轮 Playwright 隔离副本已验证；v1.1 手势组件沿用（登录自动提交/锁倒计时另见 16.9）。（浏览器，上轮；未入库）
- [x] **v1.1 浏览器（前端最终实测）**：landing 仅品牌 +「登录 / 注册 / 游客」三按钮；登录页无登录按钮，手势画完自动验证；空账号「请输入邮箱或 ADMIN_JZ」、非法账号「请输入正确的邮箱或 ADMIN_JZ」均本地拦截不发请求并 reset pad；记住邮箱全部分支（预填/取消清除/成功写/不写 ADMIN_JZ/注册与找回保存）；`ADMIN_JZ` + 错误手势 2 次 → 真实 401→429（`Retry-After: 60`）→ 动态倒计时（60→58…）→ 约 60 秒真实等待后自动解锁 → Z 手势 200 `requires_admin_token`（无 session）→「管理员验证」页 → 错 token 第 1 次 401 清空/聚焦 → 再错 429 + 倒计时 → 约 60 秒解锁 → 正确 `ADMIN_TOKEN` 进入应用；challenge 篡改 → 400 → 回登录显示过期错误；`ADMIN_TOKEN_UNCONFIGURED` 为路由注入模拟 → 留在 token 页显示 detail 并可重试成功；返回登录清 challenge；challenge/token 不出现于 DOM/文案。（测试 token 非 `.env` 真值；截图 `shots/v2-*.png`，未入库）
- [ ] 管理员用邮箱 `admin@italk.local` 登录未单独 UI 跑（后端同一管理员路径）；真实 `ADMIN_TOKEN`（`.env` 真值）未在浏览器验证（用测试 token）；`ADMIN_TOKEN_UNCONFIGURED` 为路由注入模拟。

### 16.3 游客

- [x] `GET /api/guest/status` 首访 `available:true`；`POST /api/guest/start` 返回 30/90 秒组合与 notice；重复启动 → `GUEST_USED`；`POST /api/guest/complete` 写 `completed_at`（API 级；前端不调用，见 8.1）。（pytest + 冒烟）
- [x] 游客后端流程不触及任何 LLM/evaluator、不写 `practice_sessions`/`profiles`、不占席；`guest_trials` 只增一行且未调用 complete 时 `completed_at` 为 NULL。（pytest + 冒烟）
- [x] 同 IP 每日超过 `ITALK_GUEST_MAX_PER_IP_DAY` → `429 RATE_LIMITED`。（pytest）
- [x] 清 Cookie/换浏览器可再次试玩：已知边界（不作为通过项；不宣传为安全限制）。
- [x] 上一轮 Playwright 隔离副本（旧 UI）：30s 到点、90s 自动停止（时钟快进）、M10/M19 暂停-恢复、Blob 回放/暂停、离开 `revokeObjectURL`、全程仅 auth/session + guest/status/start（0 bootstrap/analyze）、`localStorage` 无音频、座位不变、麦克风拒绝→错误卡→恢复重试；组件与接口在 v1.1 未变。（浏览器，上轮；未入库）
- [x] 上一轮 Headless Chrome：90s 自动停止后 `<audio controls>` duration `89.98s`、播放后 `currentTime` 前进 `1.12s`，服务端仅 `/api/guest/status`、`/api/guest/start`，无新增练习/账号/席位。（浏览器，上轮；未入库）
- [x] **v1.1 浏览器（前端最终实测）**：landing 点「游客」直接启动；精简文案（intro「游客试玩 · 仅一次」「3 分钟，直接开口试一次」+ 一句提示 + 三步计划；结束页「听听你刚才的表达」+ 一句「完整录音仅保存在当前浏览器内存，未上传、未分析。」）；自动到点结束、Blob 回放；退出回 landing；已使用后再次点「游客」只在按钮下方一行提示且页面仍只有 3 个按钮（不发请求）；结束页「注册」→ 注册页；全程无 bootstrap/analyze 请求；退出 confirm 统一文案。（本轮自动停止用时钟快进验证；真实 30s 计时沿用上一轮；截图 `shots/v2-*.png`，未入库）
- [ ] 游客同 IP 日限（`429 RATE_LIMITED`）在浏览器 UI 的提示未单独操作验证；**M24/M02 游客题面**未单独截图验证；`?test=1` 登录后测试台本轮已验证可用，但游客本轮未再以真实 30s 墙钟重跑（时钟快进 + 上轮真实 30s 证据）。

### 16.4 模型保护与限流

- [x] `practice/start` 返回 `attempt_id` 与过期时间；能量不足 `ENERGY_INSUFFICIENT` 且不产生 attempt/不扣能量；扣能量与建 attempt 同一事务。（pytest + 冒烟）
- [x] attempt TTL、全局活跃上限（`ATTEMPT_BUSY` 且不扣能量）、warmup→practice 顺序（`WARMUP_REQUIRED`）、同 step 完成后重放返回已存结果（`X-Analysis-Replay: 1`，不重复调用模型）、无结果且 claim 仍存在时 `ATTEMPT_ALREADY_CLAIMED`、失败释放后可重试、过期 `ATTEMPT_EXPIRED` 均有覆盖。（pytest）
- [x] 并发槽默认 2：占满后等待至多 20s → `429 LLM_BUSY` + `Retry-After`；被拒时释放 attempt claim 且不消耗预算；槽位释放后同一 attempt 重试成功。（pytest；租约到期回收未单独断言）
- [x] 日预算 60（Asia/Shanghai）耗尽 → `503 DAILY_BUDGET_EXHAUSTED`；`analyses_started/completed` 计数正确；沙盒同样计入。（pytest）
- [x] 每用户日上限 → `429 USER_DAILY_LIMIT`，且该失败不消耗全局预算。（pytest）
- [x] 失败（排队超时/分析异常）释放槽位与 attempt claim，不会永久占槽；已自增的用户日计数/预算不退还。（pytest）
- [x] **100 秒整请求超时**：`tests/test_user_system.py::test_analysis_timeout_returns_504_and_releases_attempt_claim` 自动化覆盖（超时 504 无 `code`、claim/槽位释放、同 attempt 重试、计数与能量不退）；另冒烟将 `ITALK_ANALYSIS_TIMEOUT_S` 设 5s + stub 睡 6s，实测约 5.0s 返回 504、重试成功。（pytest + 冒烟）
- [x] **约 60s 断连结果恢复**：`tests/test_user_system.py::test_analysis_result_recovery_endpoint_and_idempotent_retry` 覆盖 `GET /api/analysis/result`（done/running/failed/none、`Cache-Control: no-store`、owner 隔离、非法 kind）；`tests/test_edgeone_migration.py::test_pg_analysis_result_roundtrip_and_failed_guard` 覆盖 PG `analysis_results` 往返与 `done` 不被失败覆盖；超时用例额外断言 `failed/TIMEOUT_504` 与重试后 `done`。（pytest）
- [x] **长音频 ASR 回退与诊断**：`test_stepfun_long_audio_skip_full_omni_and_short_audio_keeps_fallback` 验证 >34s 跳过整段 OMNI、短音频保留整段回退；`test_stepfun_total_timeout_caps_slow_attempt` 验证总预算取消；`test_omni_chunk_total_timeout_and_net_diagnostics` 验证分片总预算与 `net`；`test_mp3_omni_fallback_uses_mp3_format` 验证 MP3 `format/data URI`；`test_long_stepfun_failure_forces_chunked_retry_even_with_low_speech` 验证低有效语音强制重试与单 chunk 强制二分；`test_phase_timer_finalize_open_records_inflight_span` 验证失败诊断含未完成 span；`test_edgeone_json_uses_current_max_duration_and_regions_schema` 锁定当前部署 schema。（pytest）
- [x] **本地测试台直注豁免**：测试台启用时前端带 `X-iTALK-Test-Bypass: 1`，仅在 `ITALK_ALLOW_TEST_MODE=1` 且非 production 时令 analyze 免 attempt（200）；关闭测试模式后同一请求仍 `409 ATTEMPT_REQUIRED`；不改变并发槽/日预算/用户日桶；pytest（`test_test_workbench_bypass_skips_attempt_only_when_test_mode_allowed`）+ lead 手工接口冒烟（on→200、off→409）；测试台「正式账号 production」目标与直达实战直注音频因此可用。（pytest + 手工冒烟）
- [x] `weekly-report?refresh=true` 每用户 10 分钟 1 次；第二次 → `429 RATE_LIMITED` + `Retry-After`，非 refresh 不受影响。（冒烟，上轮；逻辑未变）
- [x] 周报（懒生成与 refresh）的 LLM 调用**尚未**纳入并发槽/日预算——已知缺口，待补齐（不计为通过）。
- [ ] “预算 `<=0` 立即止血”“`model_calls`/tokens 由 `ai_clients` 累计”“跨 Asia/Shanghai 自然日自动恢复”没有独立自动化断言（代码路径存在）。
- [ ] **真实 504 UI、约 60s 断连后的轮询恢复 UI、`503 DAILY_BUDGET_EXHAUSTED` 与普通网络错误分支**未在本轮浏览器实操；接口层、前端代码审阅与 pytest 已覆盖（真实复验需部署后人为断网/真机 Safari 对照）。
- [x] 上一轮 Playwright 隔离副本（旧 UI）：429 保留录音重试卡（warmup/practice 首次 analyze 注入 429 `Retry-After:1` → 重试卡/倒计时禁用→可点；重试 `attempt_id`、WAV SHA-256、warmup events/metrics 与首次一致；重试走真实后端成功；伪造 attempt → 409 `ATTEMPT_INVALID` 回首页清 attempt；`ATTEMPT_BUSY` 只 toast 不弹能量窗不扣能量）。（浏览器，上轮；未入库；**本轮最终清单未重跑该项，重试卡组件本轮未改**）

### 16.5 管理台与审计

- [x] `GET /admin` 返回管理台 HTML；`GET /api/admin/overview` 未登录 401、非管理员 403；管理员可见 20 席、账号、待审核数、今日用量、邀请码过期时间；`accounts` 响应不含 `gesture_hash/salt`。（pytest + 冒烟）
- [x] approve/reject/disable/enable/revoke-sessions 的状态机与席位/会话副作用正确；`NOT_PENDING`、`CANNOT_DISABLE_ADMIN`、无空席 `SEAT_FULL`、启用补占最低空席。（pytest + 冒烟）
- [x] 审计事件落库：`local_admin_bootstrap`、`local_admin_migrated`、`local_admin_gesture_refresh`、`admin_2fa_challenge`、`admin_2fa_success`、`admin_token_fail`、`signup`、`admin_approve`、`admin_reject`、`admin_disable`、`admin_enable` 等已观测；`signup_ip_hash` 为 HMAC 而非明文 IP；旧 `admin_gesture_bootstrap` 已移除。（pytest + 冒烟）
- [x] `GET /api/clips/{filename}`：本人可取；未登录 401；他人/不存在 404；旧 `/clips/*` 不再提供（404）；MP3/WAV `Content-Type` 正确；`Range: bytes=0-1` → 206、越界 → 416、非法/多段回退 200；Blob 回退路径同样通过。（pytest + Node 契约脚本 17 项 + Headless Chrome 真实媒体请求）
- [x] 上一轮 Playwright 隔离副本（旧 UI）`/admin` 回归：报名开关、邀请码轮换（7 天/永不过期、空值 null）、一次性明文、复制、刷新后不再显示、通过/拒绝、停用/启用/撤销会话、确认弹窗、错误横幅、403 拒绝态与重新检查恢复、UTC→本地时间、390px/1440px、浅/深色截图、账号表横向滚动；本轮 admin.js 仅调整 `ADMIN_JZ`/管理员验证拒绝文案与 `local_admin` 标签，主要交互未变。（浏览器，上轮；未入库）
- [x] 上一轮 Headless Chrome 159：`/admin` 加载、生成邀请码、普通用户访问显示「无权限访问管理台」、同 IP 待审核→通过、0 exception / 0 console error / 0 failed 或 ≥400 请求；本轮登录流程与拒绝文案变化，待 16.9 复核。（浏览器，上轮；未入库）
- [x] **v1.1 浏览器（前端最终实测）**：以 `ADMIN_JZ` + 固定 Z + `ADMIN_TOKEN` 两步登录后进入应用（管理员身份）、「我的」与管理台正常，邀请码轮换正常；`admin.html`/`admin.css` 本轮未改、`admin.js` 仅将无权限文案改为「…请先在 iTALK 使用 ADMIN_JZ 登录并完成管理员验证，再打开本页。」，上一轮 Playwright 对报名开关/通过/拒绝/停用/启用/撤销会话/复制/横滚/主题等证据仍适用（旧 UI、未入库）。
- [ ] 未登录/非管理员拒绝态**新文案的布局/交互**未在本轮最终清单单独列明（仅代码改动 + 上轮旧文案已验证）；账号表 `local_admin`「本地管理员」标签未单独截图验证。

### 16.6 自动化与浏览器回归

- [x] **全量自动化（2026-12-27 切片播放修复 + 断连恢复/ASR 修复）**：`PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q` → **`84 passed, 1 warning in 22.33s`**；无 skip/xfail；切片播放修复新增 4 项（`test_clip_delivery_range_mp3_and_wav_local`、`test_clip_delivery_range_blob_fallback`、`test_edgeone_clip_handler_avoids_unsupported_pg_or_and_supports_range`、`test_edgeone_clip_handler_contract_harness`），另 `node scripts/test_clip_handler.mjs` 17 项通过；原有 9 项回归见 14.7/16.4（`test_analysis_result_recovery_endpoint_and_idempotent_retry`、`test_stepfun_long_audio_skip_full_omni_and_short_audio_keeps_fallback`、`test_stepfun_total_timeout_caps_slow_attempt`、`test_omni_chunk_total_timeout_and_net_diagnostics`、`test_mp3_omni_fallback_uses_mp3_format`、`test_long_stepfun_failure_forces_chunked_retry_even_with_low_speech`、`test_edgeone_json_uses_current_max_duration_and_regions_schema`、`test_pg_analysis_result_roundtrip_and_failed_guard`、`test_phase_timer_finalize_open_records_inflight_span`）。
- [x] **历史全量自动化（v1.1）**：`PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest tests -q` → **56 passed, 0 failed, 1 warning**；QA `65.65s`、作者复跑 `62.24s`（区间 `62.24–65.65s`）；**无 skip/xfail**；`test_mvp_e2e.py` 16 项（14 非 live + 2 live 通过）+ `test_user_system.py` 40 项（33 函数 + 匿名路由参数化 8 例；较上轮 +10）。
- [x] 测试基线：`tests/conftest.py`（`ITALK_ENV=test`、`ITALK_ALLOW_TEST_MODE=1`、`ITALK_DEV_ECHO_OTP=1`、`ITALK_LOCAL_ADMIN_BOOTSTRAP=0`、`ADMIN_TOKEN=qa-admin-token`、`ITALK_ADMIN_TOKEN=""`、测试密钥、放大限额）与每测试独立 SQLite；`tests/qa_helpers.py` 含 ADMIN_JZ 两步登录辅助；不改生产代码。
- [x] **上一轮浏览器证据（`[0.2.0]`，旧 UI）**：Headless Chrome 159（CDP）+ 前端 Playwright 隔离副本（未入库）的详细清单见 16.8；**不作为 v1.1 landing/登录自动验证/2 次 60 秒倒计时/ADMIN_TOKEN 二步的验收依据**，仅作未变更组件（手势盘、游客、管理台按钮、429 重试卡）的参考。
- [x] **v1.1 浏览器回归（前端最终实测；非仓库自动化）**：隔离副本 `/tmp/italk-ui-test`（独立 DB + 真实 Chrome；静态文件与项目 `static` 逐文件一致；测试 token 非 `.env` 真值；测试服务已停）+ 截图 `shots/v2-*.png`（未入库）。已实测见 16.9：landing 三按钮、登录自动验证 + 本地校验 + 记住邮箱全部分支、`ADMIN_JZ` 错误手势 2 次真实 60 秒倒计时与解锁、管理员验证页（错 token 401/再错 429+倒计时/正确 token 进入/challenge 篡改 400/503 路由注入/返回登录清 challenge）、注册深链与关闭/满额提示、忘记手势重置、游客从 landing 启动与回落地/回放、会话过期回 landing、test-mode 登录后 `?test=1` 正常。**注意：本轮游客自动停止用时钟快进（真实 30s 沿用上轮）；管理员用邮箱登录、真实 `.env` ADMIN_TOKEN 值、真实 SMTP、0 控制台计数未在本轮最终清单中单列。**
- [x] **lead 真实本地环境复核（v1.1，2026-12-27）**：以项目真实 `prototype-py/data/italk.db`（`ADMIN_JZ` 固定 Z 已落库、0 席、`signup_open=1`）与真实 `.env` 的 `ADMIN_TOKEN` 值，用 Playwright + 真实 Chrome 复核：landing 文本恰为「即席 iTALK / 登录 / 注册 / 游客」且恰 3 个按钮；登录页无提交按钮，仅「返回」+9 点+「重画」+「忘记手势？」；`ADMIN_JZ` 错手势第 1 次 401→第 2 次 429「请 60 秒后再试」且手势盘 disabled；清 guard 重载后 Z 手势 →「管理员验证」密码输入 → 错 token 401 → 真实 `ADMIN_TOKEN` 200 → 进入主页 → `/admin` 200 显示账号列表与 ADMIN_JZ；未捕获 JS pageerror=0（控制台只有故意触发的 401/429 网络响应与 favicon 404 日志）。
- [ ] **最终未验项（保持待补，不计为通过）**：真实模型 key 下完整 90s 录音 → AI 评分 → 切片 → 微自省 → 周报的浏览器闭环（live pytest 仅 API 层）；真实 504 UI；真实 iOS Safari 触屏/剪贴板降级；待审核 8 秒自动轮询未真实等满 8s；M24/M02 游客题面未单独截图；503 预算耗尽 / 网络错误 UI 分支；游客同 IP 429 的 UI 提示；注册页两次手势不一致/弱手势内联与待审核页未在本轮最终清单重述；管理员邮箱登录 UI、真实 SMTP、ADMIN_TOKEN_UNCONFIGURED 为路由注入模拟（真实 `.env` ADMIN_TOKEN 主链路由 lead 复核，见上）；测试台「正式账号 production」目标未在本轮浏览器单独验证（`X-iTALK-Test-Bypass` 由 pytest + lead 手工接口冒烟覆盖）。
- [ ] **自动化脚本之外的“真实浏览器回归”没有固化为仓库测试**：两轮浏览器证据均为手工/临时隔离副本；后续如需 CI 回归需另接 Playwright 等浏览器自动化。
- [ ] `uv run` 入口的实机命令（本环境使用 `.venv/bin/python -m pytest` 等价实跑；`README` 标准命令保留供本机/CI 使用）。

### 16.7 本轮接口冒烟（v1.1，隔离临时 SQLite，不触碰 `prototype-py/data`，无真实模型）

| 组 | 结果 | 覆盖要点 |
| :--- | :--- | :--- |
| v1.1 认证/二步 | 29 项断言命中预期（2 项为脚本预期写错） | 新库启动 `admin_setup_available=false`；`first-gesture` → 404；`ADMIN_JZ` + Z → 200（含 `ok:true`、`requires_admin_token:true`、`admin_challenge`、`identifier`）且仅设备 Cookie（无 `italk_session`）；错 token 第 1 次 401 `ADMIN_TOKEN_INVALID`、第 2 次 429 `LOGIN_LOCKED` + `Retry-After≈60`、锁定期正确 token 仍 429；SQL 置锁过期后正确 token 200（`is_admin:true`、`admin_setup_available:false`）；篡改/手工过期 challenge → 400 `ADMIN_CHALLENGE_INVALID`；管理员 `request-code` 无 `dev_code`、`verify-code` → 400 `OTP_INVALID`；管理员会话可轮换邀请码；未知标识 2 次锁（`login_guards` 为 `ident:<HMAC>`）；普通用户首错 401、正确后清守卫；2 次错 → 429、锁定期正确手势 429；OTP 重置后清守卫并用新手势登录 200；`login_guards` 表存在。2 项脚本预期写错：实际 step1 含 `ok:true`（符合 lead 契约）、首启审计为 `local_admin_bootstrap`（非 `local_admin_gesture_refresh`） |
| v1.1 迁移 | 通过 | 预置旧 `username='ADMIN'` 管理员 → `ensure_local_admin()` 后用户名 `ADMIN_JZ`、role `admin`、固定 Z 校验通过、审计 `local_admin_migrated`；再次启动审计追加 `local_admin_gesture_refresh`；管理员账号数仍 1 |

> 上一轮（v1.0）的接口冒烟（504 超时、Cookie/Origin/安全头、周报 refresh、游客 complete、停用/回席、审计/IP HMAC 等）记录在 CHANGELOG `[0.2.0]` Verified；相关未变更能力在本轮 pytest 中也有部分覆盖（如 504 超时已自动化）。本轮浏览器证据待 16.9 回填。

### 16.8 上一轮浏览器证据摘要（`[0.2.0]`，旧 UI；历史参考，不作为 v1.1 验收依据）

- **A：Headless Chrome 159（CDP）**，本地 uvicorn + SQLite 实际库 + 临时 profile/fake microphone：旧登录门/ADMIN 首次手势（已废止）、邀请码注册、游客 30s/90s（`<audio controls>` duration `89.98s`、`currentTime` 前进 `1.12s`）、仅 guest status/start 无 analyze、`/admin` 生成邀请码/审批/普通用户拒绝、退出登录、0 exception/console error/failed 请求。
- **B：前端 Playwright 隔离副本**（`/tmp/italk-ui-test`，8766 端口 + 独立 DB，未入库，真实 Chrome 390×844 isMobile/hasTouch，无模型 key、本地降级评估）：
  - 手势盘：鼠标拖动、CDP 触屏拖动、键盘 `1–9` + Enter；中点规则（`1→3` 补 `2`、`3→9` 补 `6`、键盘 `1,3,9,6,4` → `[1,2,3,6,9,4]`）；不足 4 点抖动；重画；429 锁定 detail；
  - 429 重试 UI：注入 429 `Retry-After:1` → 重试卡/倒计时；重试 `attempt_id`、WAV SHA-256、warmup events/metrics 与首次一致；重试走真实后端成功；伪造 attempt → 409 回首页清 attempt；`ATTEMPT_BUSY` 只 toast 不扣能量；
  - 注册与审核态：`?invite=` 预填、60 秒冷却、dev_code、两次手势一致/不一致、弱手势 400 内联、名额满/关闭区分、待审核页 0 bootstrap、刷新/自动检查、审批后进应用、退出重登仍回待审核；
  - 游客：30s 到点、90s 自动停止（时钟快进）、M10/M19 暂停-恢复、Blob 回放/暂停、离开 revoke、仅 auth/session+guest/status/start、localStorage 无音频、座位不变、已用状态、麦克风拒绝→错误卡→恢复重试；
  - 管理台：报名开关、邀请码轮换（7 天/永不过期/空值 null）、一次性明文、复制、刷新不再显示、通过/拒绝、停用/启用/撤销、确认弹窗、错误横幅、403 拒绝态与重新检查恢复、UTC→本地时间、390/1440px、浅/深色、账号表横滚；
  - 其他：退出后业务 401 自动回 gate（旧文案「登录状态已过期」）、`inert` 焦点保护、通知/对话框/ARIA、未登录 `?test=1` 不启用测试台、登录后测试台正常（沙盒）。
- **上一轮仍未在浏览器验证的项**：真实模型 key 下完整 90s 录音→AI→切片→自省→周报（live pytest 仅 API 层）；真实 504 UI；真实 iOS Safari 触屏/剪贴板降级；待审核 8 秒轮询未真实等满 8s；M24/M02 游客题面未单独截图；503/网络错误 UI 分支。**这些仍未验证，继续列入本轮未验清单（16.6/16.9）。**

### 16.9 本轮（v1.1）浏览器回归（前端最终实测，非仓库自动化）

**环境**：前端在隔离副本 `/tmp/italk-ui-test`（独立 DB；静态文件与项目 `static` 逐文件一致；真实 Chrome；**测试 token，非 `.env` 真值**）；测试服务已停；截图 `shots/v2-*.png`（未入库）。**不是仓库自动化脚本**，不计入 pytest 覆盖。

| 类别 | 已验证内容 |
| :--- | :--- |
| **landing** | 仅品牌 `即席 iTALK` +「登录」「注册」「游客」三按钮；无 seat meter/tabs/tagline/lead/footnote/游客卡片/管理员首设入口。游客失败/已用只在按钮下方一行提示（如「本次游客试玩已使用，注册或登录后继续练习。」或服务端 detail），仍只有 3 个按钮、无新 CTA；该行在成功进入游客/切换视图后清除。`?invite=` 且报名开放 → 直达 signup 并预填；关闭/满额 → landing，点「注册」仍预填。 |
| **登录** | 返回「返回」→ landing；标题「登录」；账号 placeholder「邮箱 / ADMIN_JZ」；「记住邮箱」默认勾选/有记录时预填并勾选/取消勾选立即清 `italk_last_identifier`/成功且勾选仅邮箱写入/未勾选清除/不写 `ADMIN_JZ`（管理员路径不写标识）；无登录按钮/无 form，手势 ≥4 点即自动 POST；空 →「请输入邮箱或 ADMIN_JZ」、非空非法 →「请输入正确的邮箱或 ADMIN_JZ」，均 reset pad、聚焦输入、不发请求；401 显示 server detail、pad reset 可重画、状态「手势未通过，请重新绘制」并抖动；429 动态「请 N 秒后再试」（`Retry-After` 缺省 60）、pad/账号/checkbox 禁用、期间点击/键盘不提交、到 0 自动解锁 reset pad「请重新绘制手势」并清错误；离开视图停 timer 保留剩余锁、回登录/管理员验证页继续显示剩余倒计时；刷新后内存锁不保留（再次请求后端仍 429 会重新开始）；「忘记手势？」保留。 |
| **管理员验证 + 真实锁定** | `ADMIN_JZ` + 错误手势 2 次 → 真实 401→429（`Retry-After: 60`）→ 动态倒计时 60→58… → **约 60 秒真实等待**后自动解锁 → Z 手势 200 `requires_admin_token`（无 session）→「管理员验证」页（标题/`ADMIN_TOKEN` password/「验证」/「返回登录」/Enter）。错 token 第 1 次 401 清空并聚焦、留在本页；再错 429 + 倒计时 → **约 60 秒真实等待**后解锁；正确 token 进入应用（admin 身份、我的、管理台、邀请码轮换正常）。challenge 篡改 → 400 → 回登录显示过期错误；`ADMIN_TOKEN_UNCONFIGURED`（路由注入模拟）留在 token 页显示 detail、清空可重试并成功；返回登录清 challenge；challenge/token 不出现在 DOM/文案；空 token 本地「请输入 ADMIN_TOKEN」不发请求。 |
| **注册 / 找回** | 注册标题「注册」、返回 landing、无 tabs；邀请码 hint「区分大小写，建议直接粘贴」；关闭/满额最小提示（「本轮名额已满，暂无法注册。」/「本轮暂未开放报名，请稍后再试。」）且输入/手势盘禁用；dev_code 醒目块（无 dev_code 时短状态「验证码已发送，请查收邮箱」）；本地校验短文案（「请输入 6 位验证码」「请先绘制手势（至少 4 个点）」「请再画一次确认」「两次手势不一致，请重画」）；成功保存邮箱，可能进待审核页。找回标题「找回手势」、返回 landing、字段不变、按钮「重置手势并登录」；G1→G2 重置成功、旧手势 401、新手势可登录。 |
| **游客** | 从 landing「游客」直接启动，无 bootstrap/analyze；intro 文案精简为「游客试玩 · 仅一次」+「3 分钟，直接开口试一次」+ 1 句提示 + 三步计划；自动到点结束（本轮时钟快进）、Blob 回放；退出回 landing 并 confirm；已使用后再次点「游客」仅一行提示（3 按钮不变、不发请求）；结束页「注册」→ signup、「返回首页」→ landing；页内「返回登录」/「领取试用名额」/旧 disclaimer 全部移除。 |
| **会话/其他** | 退出登录回 landing；业务 401 清空应用状态回 landing + toast「登录状态已过期，请重新登录」；待审核页发现未登录 → 默认视图 + toast「登录状态已失效，请重新登录」；pending 审批通过 hardReload 进应用；登录后 `?test=1` 测试台正常（沙盒）；`inert` 焦点保护与返回路径正常。 |
| **我的/管理台** | 账号区管理员空邮箱 fallback 改 `ADMIN_JZ`、meta 去重（普通用户仅徽章「试用成员」；管理员徽章「管理员」+「用户名 ADMIN_JZ」+ 管理台链接）；`admin.js` 无权限文案改为「…请先在 iTALK 使用 ADMIN_JZ 登录并完成管理员验证，再打开本页。」；管理台邀请码轮换正常。 |

**仍未被浏览器验证（最终未验清单，同 16.6）**：真实模型 key 下完整 90s 录音 → AI 评分 → 切片 → 自省 → 周报（隔离副本无 key、本地降级评估；live pytest 只覆盖 API 层）；真实 504 UI；真实 iOS Safari 触屏/剪贴板降级；待审核 8 秒自动轮询未真实等满 8s；M24/M02 游客题面未单独截图；503 预算耗尽 / 网络错误 UI 分支；游客同 IP 429 UI 提示；注册页两次手势不一致/弱手势内联与待审核页未在本轮最终清单重述；管理员邮箱 `admin@italk.local` 登录未单独 UI 跑；真实 `.env` 的 `ADMIN_TOKEN` 值未在浏览器验证（用测试 token）；`ADMIN_TOKEN_UNCONFIGURED` 为路由注入模拟；真实 SMTP 未测（dev_code）；本轮游客自动停止用时钟快进（真实 30s 沿用上轮）；测试台「正式账号 production」目标未在本轮浏览器单独验证（`X-iTALK-Test-Bypass` 由 pytest + lead 手工接口冒烟覆盖）；0 控制台/网络错误计数未在本轮最终清单中单列。

> 说明：以上为前端最终浏览器实测 + 隔离副本证据，**未入库**、非仓库自动化；测试服务已停。**真实 60 秒锁定本轮已在浏览器真实等待两次**（手势锁定 + 错 token 锁定）；pytest 中 60 秒到期仍是 SQL 置过期模拟（两者口径不同，分别记录）。

## 17. 已知限制与后续升级

1. **本地 SQLite 默认、线上 PG 待复验**：本地默认 SQLite；`BEGIN IMMEDIATE` 依赖单进程串行写。EdgeOne PostgreSQL 迁移脚本与适配层已就绪，但 2026-12-27 本次修复后仍需重新部署、执行 `005_analysis_results.sql` 并复验（第 15 节）；多实例锁/原子性依赖 RPC 与租约。
2. **管理员开通与登录**：生产管理员通过 `ITALK_ADMIN_EMAIL` 邮箱验证码开通的路径**尚未实现**；当前只有本地 `ITALK_LOCAL_ADMIN_BOOTSTRAP` 后门（生产可强制关闭）。本地 `ADMIN_JZ` 使用**公开的固定 Z 手势**，登录安全实际依赖 `ADMIN_TOKEN` 的强度与保管（本地 `.env` 的开发 token 不得用于生产）；`ADMIN_TOKEN` 丢失时只能改本机 `.env` 后重启；管理员禁止邮箱 OTP 重置手势；没有“创建管理员/邀请同事为管理员”的 UI。
3. **周报 LLM 未纳入护栏**（待补齐）：`GET /api/weekly-report`（懒生成与 `refresh=true`）触发的模型调用不占 `llm_slots`、不计入 `llm_usage_daily` 预算；当前只对 refresh 做每用户 10 分钟节流。
4. **无手机号验证**：仅邮箱 OTP；手机号与短信通道为预留升级（7.8）。
5. **设备/IP 防线的边界**：清 Cookie / 换浏览器可绕设备唯一与游客一次限制；CGNAT 共用 IP 的正常用户可能被要求人工审核；本地直连可伪造 `EO-Connecting-IP` 头影响 IP 频控，线上必须由 EdgeOne 注入/覆盖。
6. **邮件通道**：仅 dev echo 与基础 SMTP；未接腾讯云 SES、无退信/重试/模板管理；未配置 SMTP 时验证码无法送达（503）。
7. **无账号自助删除/改邮箱/改手势（已登录状态下）**：普通用户忘记手势只能走邮箱重置并撤销全部会话（管理员账号不支持 OTP 重置，只能本地重写固定 Z）；账号停用由管理员操作，无自助注销；`audit_events` 只写不读，无审计查询 API；`last_seen_at` 未持续更新（`touch_session` 未接入），会话不滑动续期；「记住邮箱」仅预填账号，不延长会话。
8. **清理任务缺失**：`auth_sessions`（过期/撤销）、`email_otps`、`practice_attempts`、`rate_limits`、`login_guards`（过期锁在下次检查时删除，其余行保留）、`guest_trials`、`audit_events`、旧切片均无定期清理；本地原型数据量小可接受，线上需定时任务与保留策略。
9. **登录/重置的枚举与验证码细节**：注册路径会明确返回 `EMAIL_TAKEN`（注册场景可接受）；重置路径对未知邮箱/禁用账号/管理员统一响应，但注册验证码请求对已注册邮箱返回 `EMAIL_TAKEN`；一次性邮箱黑名单有限；`googlemail.com` 与 `gmail.com` 不合并；未知标识的登录守卫键为 `ident:<HMAC(小写去空白 identifier)>`，不同大小写/`+tag` 变体在“未知标识”层面可能形成不同键（账号存在时按 `acct:<id>` 归一）。
10. **手势与登录锁的安全边界**：4–9 点空间与弱图案限制下熵有限，普通用户仅靠 PBKDF2 200k + pepper + 2 次/60 秒登录锁；无 MFA/设备管理；重置验证码是最重要的找回通道，需保护好邮箱。**每账号仅 2 次失败即锁 60 秒**意味着知道账号标识的人可故意输错两次造成最长 60 秒的临时锁定（低阈值换低误伤/高安全性；锁定期不泄露“账号存在/手势对错”，用户可等 60 秒或用邮箱 OTP 重置解除；未知标识同样 2 次/60 秒）。管理员固定 Z 已公开，二步 `ADMIN_TOKEN` 是实际安全边界；`admin_challenge` 为无状态 HMAC（5 分钟 TTL），**未做一次性消费/重放记录**（有效期内重放仍需正确 token）。
11. **超时/并发/恢复边界**：后端已用 `asyncio.wait_for` 实现 100 秒整请求超时（`ITALK_ANALYSIS_TIMEOUT_S`，超时 504 并释放 claim/槽位，504 无 `code`）。前端未主动 `AbortController` 中止；正常 504 走重试卡，客户端/链路提前断连（如 iOS Safari/WebKit 约 60s 默认请求超时）时由 `recoverAnalyzedResult()` 轮询 `GET /api/analysis/result` 最长约 55 秒兜底。已知边界：① 恢复依赖 `analysis_results` 迁移与后端进程在断连后继续运行到完成（实测 EdgeOne 在函数预算内会继续执行；若函数被强制杀死则只能 `failed/STALE_RUNNING` 后重试）；② 若请求在写 `running` 前被切断（如排队等槽阶段），恢复会很快返回 `none` 并回到重试卡；③ 结果 JSON 保存/查询为 best-effort，失败只记 `analysis_result_store_failed` warning，不阻断主链路；④ `llm_slots` 租约 120 秒略长于 100 秒请求预算，极端情况下（事件循环阻塞/取消不及时）仍有租约被抢占的边界；⑤ 恢复轮询只在页面存活时有效，刷新/关闭页面后 `attempt_id` 丢失（如需跨刷新恢复需另存 `sessionStorage`，本轮未做）。上线前应结合 EdgeOne 函数上限做压测并核对长尾。
12. **测试模式后门**：`ITALK_ALLOW_TEST_MODE=1` 时 `X-iTALK-User-Id: test-sandbox-user` 可免登录访问沙盒数据；本地 `.env` 默认开启仅用于开发，生产必须设 `ITALK_ENV=production` 与 `ITALK_ALLOW_TEST_MODE=0`（代码已强制 production 关闭）。
13. **前端交互（另见 design.md）**：游客回放使用浏览器内存 Blob，离开页面即丢失；不提供下载；游客组合固定 `lang_pref="random"`（不读取任何账号的语言设置）。

---

## 18. 变更记录

| 日期 | 版本 | 变更 |
| :--- | :--- | :--- |
| 2026-12-27 | `v1.1.2` | **线上切片播放器 0:00/0:00 修复**：根因为 EdgeOne Node 路由 `api/clips/[filename].js` 调用 `@edgeone/makers-pg@0.0.2` 不存在的 `.or()` 致函数异常；改用两次受支持的 `.in()` 并行查询；Blob 读取统一 `consistency:"strong"`；Node/Python Blob 回退/本地统一支持单段 Range `206/416` 并新增 `onRequestHead`；`package.json` 固定 `@edgeone/makers-pg@0.0.2` / `@edgeone/pages-blob@0.0.21`；新增零依赖 `scripts/test_clip_handler.mjs`（17 项）与 pytest 第 10 节 4 项；pytest `84 passed`；Headless Chrome 159 实测 13.716s MP3 切片可播放/seek；**需重新部署并在真实反馈页与 iPhone Safari 复验**。 |
| 2026-12-27 | `v1.1.1` | **约 60s 断连结果恢复 + 长音频 ASR 回退修复**：`edgeone.json` 改用当前官方 schema `cloudFunctions.maxDuration=120` + `cloudFunctions.regions.overseas=["ap-singapore"]`（原根级 `overseasRegions` 无效；`maxDuration` 原本合法；60s 更可能来自 iOS Safari/WebKit 客户端超时，待 curl/真机对照）；新增 `analysis_results` 表（`migrations/005_analysis_results.sql`，48h 清理）、`GET /api/analysis/result`、`done` 幂等重放（`X-Analysis-Replay`）与 `409 ANALYSIS_RUNNING`；前端断连后自动轮询取回评分；StepFun 单次总预算 30s、OMNI 分片总预算 30s、长音频（>34s）失败跳过整段 OMNI 直走停顿分片 OMNI 并加 `duration_hint_s` + 强制二分护栏；修复 MP3 整段 OMNI `format`；失败诊断补充 tcp/tls/up/ttfb/rd 分阶段耗时并放宽 `error_msg` 到 480；pytest `80 passed`（实际耗时见 CHANGELOG）。 |
| 2026-12-27 | `v1.1` | **UX 迭代**：极简 landing（仅品牌 +「登录 / 注册 / 游客」）；登录页账号（邮箱/`ADMIN_JZ`）+ 手势画完即自动验证（无登录按钮）+ 记住邮箱；登录守卫 `login_guards` **2 次失败/60 秒 `LOGIN_LOCKED`**（取代旧 5 次/15 分钟与 `GESTURE_LOCKED`；未知标识同样锁定；手势与 token 共用守卫）；本地管理员 `ADMIN_JZ` 固定 Z 手势（旧 `ADMIN` 启动时就地迁移）+ **`ADMIN_TOKEN` 二步验证**（`POST /api/auth/admin/verify-token`、5 分钟 HMAC `admin_challenge`、`ADMIN_TOKEN`/`ITALK_ADMIN_TOKEN`）；管理员禁用邮箱 OTP 重置；删除 `POST /api/auth/admin/first-gesture` 与首次设置流程（`admin_setup_available` 恒 false）；新增 `login_guards` 表（用户系统共 12 表）与 `ADMIN_TOKEN` env；`scripts/local_admin.py` 增 `reset-guest`、`reset-gesture` 改为重写固定 Z；文案精简。同步更新 README、design（v3.6）、MVP、架构与 CHANGELOG `[0.2.1]`；自动化/浏览器最终验证结果见 CHANGELOG。 |
| 2026-12-27 | `v1.0` | 首版：新增用户系统（账号/9 宫格手势/邮箱 OTP/会话/20 席邀请制/防抢注/游客/ADMIN 管理台/LLM attempt-并发槽-日预算-每用户上限/审计），配套本地 SQLite 表结构与 API；同步更新 README、AGENTS、design、MVP、技术架构与 CHANGELOG。EdgeOne/PostgreSQL/SES/COS 迁移与生产管理员路径标为待实施。 |
