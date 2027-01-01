# 即席（iTALK）— 每天 3 分钟的 AI 即兴表达健身房

> **当前阶段**：`Stage 1 · 本地全功能原型已验证`（中/英即兴表达闭环 + 外挂式测试模式 + 用户系统 v1：20 席邀请制 / 9 宫格手势 / 游客试玩 / ADMIN 管理台）  
> **最后更新**：`2027-01-01`  
> **Figma 设计稿**：[iTALK — MVP Mobile UI v3.0](https://www.figma.com/design/PkdHtlqxR0W29XvOcP9EkQ?node-id=8-36)

基于斯坦福沟通专家 Matt Abrahams 的 **“练习（Practice）+ 自省（Reflect）+ 反馈（Feedback）”** 闭环，通过 **30 秒破冰 → 瞬时正反馈 → 90 秒即兴实战 → 60 秒 AI 双切片反馈与微自省**，帮助表达者在无背稿压力下建立临场自信。

---

## 1. 文档导航与单一事实源（Single Source of Truth）

仓库所有文档均按职责切分，遵循**“一份信息只在一个主文档中定义，其他文档通过链接引用”**原则：

| 文档 | 定位（SSOT 职责边界） | 适用读者 / 维护触发时机 |
| :--- | :--- | :--- |
| **[README.md](./README.md)** | 项目总览、当前进度、本地启动命令、文档索引 | 入口总览；里程碑推进或目录结构变化时更新 |
| **[iTALK_MVP.md](./iTALK_MVP.md)** | 产品定义、3 分钟闭环规则、MVP 功能范围与红线边界 | 需求变更、增减训练模块或调整产品边界时更新 |
| **[iTALK_User_System_Design.md](./iTALK_User_System_Design.md)** | 用户系统 SSOT：角色矩阵、20 席邀请制、注册/登录/找回手势、9 宫格手势规范、防抢注、游客试玩、LLM attempt/并发槽/日预算、新表结构、API 与错误码、环境变量、验收清单、EdgeOne 迁移（待实施） | 改 `auth.py` / 用户、游客、名额、限流、并发预算逻辑或 `.env` 中 `ITALK_*` 时更新 |
| **[iTALK_Training_Methods_DB.md](./iTALK_Training_Methods_DB.md)** | 32 项表达训练方法原子库与迭代路线池（M01–M32） | 新增训练方法、调整 MVP 入选/迭代状态时更新 |
| **[iTALK_Achievement_System_Design.md](./iTALK_Achievement_System_Design.md)** | 28 项 Duolingo 风格五分支成就树、绕口令竞速成就、原创盾牌徽章体系与判定规范 | 调整成就树分支、节点阈值、徽章资源或进度计算逻辑时更新 |
| **[iTALK_Scoring_XP_Level_Design.md](./iTALK_Scoring_XP_Level_Design.md)** | 30s/90s 练习评分公式、三维 XP 映射与即席能力值等级体系 | 调整声学/AI 评分公式、XP 权重或能力值阶位规则时更新 |
| **[iTALK_Economy_Items_Energy_Design.md](./iTALK_Economy_Items_Energy_Design.md)** | 道具、紫水晶、能量值与免断签盾牌经济闭环设计 | 调整道具定价、持有上限、每日重置或兑换规则时更新 |
| **[iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)** | 模型 API 实测可用性、双通道路由、声学 DSP、数据表结构、部署方案 | 修改 `.env.example` / `model_selection.py`、AI 管线、DSP 算法或数据库表结构时更新 |
| **[design.md](./design.md)** | 移动端 UI/UX 设计规范、Design Tokens、页面交互与 Figma 映射 | 调整视觉令牌、页面结构、交互状态或更新 Figma 稿时更新 |
| **[CHANGELOG.md](./CHANGELOG.md)** | 按版本/日期记录功能交付、实测验证与修复历史 | 每次有意义的功能开发、体验优化或架构升级后追加 |
| **[AGENTS.md](./AGENTS.md)** | AI 协作与项目文档同步维护契约（触发矩阵 + 提交前检查清单） | 协作流程或工程护栏调整时更新 |

---

## 2. 当前项目进度总览

- [x] **产品设计与训练方法库**：完成 3 分钟闭环规格与 32 项训练方法评级（`M01–M32`）。
- [x] **模型 API 实测与弹性路由**：对齐 [model_selection.py](./model_selection.py) 与 `.env`，实测打通 `qwen3.8-omni-flash`（原生音频保真转写 + 听觉诊断）与 `deepseek-v4.1-flash`（JSON 结构化评估），预留 StepFun `stepaudio-2.5-asr` 自动切换位。
- [x] **移动端 UI 设计 v1**：完成 Figma 5 大核心页面 + `iTALK Tokens` 变量体系，同步维护 [design.md](./design.md)。
- [x] **本地沙盒免登录（2027-01-01）**：`ITALK_LOCAL_AUTO_LOGIN`（默认 `0`，仅本地 SQLite）—— 本地打开即进主界面，显式退出后回 landing 并保留「进入本地沙盒」入口；四层护栏锁定线上不可启用（production / PG / 测试模式关闭）。
- [x] **阶段一本地全功能原型（`prototype-py/`）**：
  - 完整实现 3 项 30s 破冰（`M01` / `M24` / `M02`）+ 5 项 90s 实战（`M06` / `M07` / `M09` / `M10` / `M19`）+ 4 维仪表盘 + 气场红牌 + **无 `ffmpeg` 纯 Python `wave` 音文对齐自适应 WAV 切片** + 20s 微自省 + 周复盘对比卡。
  - **UI v3.4 单主色克制体验、设置与 28 项极简轮廓风分级成就徽章**：在保持个人网站昼/夜暖色基调的前提下，采用 Duolingo 风格单页唯一主色（90/9/1：陶土赤褐 / 鼠尾草绿 / 石板青蓝 / 绛紫 Amethyst）、常驻无边框顶部状态栏（全 Tab 左上角统一品牌标 + `即席`；「我的」右侧仅保留紫水晶）、原创多层卡通 SVG 资产图标、3-Tab 导航（「今日 / 周复盘 / 我的」）；「我的」页支持横向道具/成就卡、底部极简兑换弹窗、**外观（浅色/深色/系统）与练习语言（中文/随机/英文）平铺单选设置**，以及 **5 大分支 28 项成就树（含绕口令能手/高手/大师 10s/7s/5s 3 遍 ≥99% 系列）与全套 28 枚按难度设色（`T1 绿 → T2 蓝 → T3 金 → T4 紫`）的极简轮廓风纯矢量 SVG 盾牌徽章**（详见 [design.md](./design.md)、[成就树设计](./iTALK_Achievement_System_Design.md)）。
  - 支持**中文与英文**双语口语闭环：内含 **10 条经典中文绕口令（含“灰化肥会挥发”）+ 10 条流传广泛的英文绕口令**及中英双语全套热身/实战题库，自动适配 WPM/CPM 语速、双语填充词与预先道歉检测。
  - **外挂式测试模式（Test Mode，v3.5 起需先登录）**：登录后访问 `/test`（或 `/?test=1` / 设置 `ITALK_TEST_MODE=1` / 按 `Ctrl+Shift+T`）在手机壳外部展开测试控制台，在保证用户版 UI 交互 100% 一致的前提下，支持任选全部训练模式与随机项词库、沙盒账号隔离与场景预设、免麦语音合成/音频直传实测、零 API UI 状态快览、经济道具快捷调参以及 DSP/音文对齐诊断检视。
  - **用户系统 v1、游客试玩与 ADMIN 管理台**：landing（未登录仅品牌 +「登录 / 注册 / 游客」三按钮；`?invite=` 深链直达注册）、登录页（账号 + 9 宫格手势画完即验、无登录按钮、可选「记住邮箱」；**2 次失败/60 秒锁定 `LOGIN_LOCKED`**）、20 席公开邀请码试用（邀请码仅存摘要、可轮换/设过期）、邮箱验证码注册与普通用户忘记手势重置（重置撤销全部旧会话并清登录守卫）、同设备 Cookie 唯一 + 同 IP 24h 第二账号进 `pending_review` + 一次性邮箱黑名单 + OTP 频控、本地管理员 `ADMIN_JZ`（固定 Z 字形手势 `1→2→3→5→7→8→9` + **`ADMIN_TOKEN` 二步验证**）与 `/admin` 管理台（席位/审核/轮换邀请码/报名开关/停用启用/撤销会话/今日用量）、游客一次 3 分钟试玩（零 LLM、零上传、仅本机 Blob 回放、不占席位不留练习数据）、`practice/start` 的 attempt 机制 + 全局并发槽 + 每日预算 60 + 每用户日上限 8 + 100 秒分析超时 + 429/504 保留录音重试、`/api/clips` 仅本人可取、Origin 校验与安全响应头。详细规则、API、表结构与验收清单见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md)。
  - **UX 迭代 v1.1（2026-12-27）**：未登录改极简 landing（品牌 +「登录 / 注册 / 游客」）；登录页账号（邮箱/`ADMIN_JZ`）+ 手势画完即自动验证 + 记住邮箱；登录失败 **2 次/60 秒 `LOGIN_LOCKED`**；本地管理员 **`ADMIN_JZ`** 固定 Z 手势（旧 `ADMIN` 自动迁移）+ **`ADMIN_TOKEN` 二步验证**，首次设置手势流程已删除；注册/找回/待审核/游客文案精简；游客从 landing 直接进入、「返回首页」回 landing。详见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) 与 [design.md](./design.md) v3.6。
  - **2026-12-27 两个线上问题的修复**：① 约 61s 断连导致 85s 完成的评分无法显示：后端 85s 成功落库说明函数未被 60s 杀死，原 `cloudFunctions.maxDuration:120` 本已合法；60s 更可能来自 iOS Safari/WebKit 默认请求超时或链路（待真机/curl 对照确认），根级 `overseasRegions` 则是无效字段。已将 [edgeone.json](./edgeone.json) 按当前官方 schema 整理为 `cloudFunctions.maxDuration=120` + `cloudFunctions.regions.overseas=["ap-singapore"]`；真正兜底结果丢失的是新增 `analysis_results` 表（PG 迁移 [005_analysis_results.sql](./migrations/005_analysis_results.sql)）与 `GET /api/analysis/result`，前端断连后自动轮询取回评分，重复提交幂等返回已存结果（`X-Analysis-Replay`）且不重复调用模型；② 50.2s 录音 StepFun `ReadTimeout 38273ms` → 整段 OMNI `WriteTimeout 21312ms` → 分片重试 `+19.2s` 的 85s 长尾 → StepFun 单次总预算 30s、长音频（>34s）失败跳过整段 OMNI 直走停顿分片 OMNI（分片单次总预算 30s），并在诊断日志补充 `tcp/tls/up/ttfb/rd` 分阶段耗时。详见 [CHANGELOG.md](./CHANGELOG.md) `[Unreleased]`；**上线需重新部署并执行 005 迁移后复验**。
  - **2026-12-27 内嵌播放器 0:00 / 0:00 修复**：线上评分成功且切片时间点正常，但两个 `<audio>` 均无法播放。根因是 EdgeOne Node 切片路由 `cloud-functions/api/clips/[filename].js` 调用 `@edgeone/makers-pg@0.0.2` **不存在的 `.or()`**，请求抛 `TypeError` 致音频 GET 失败；同时补齐 Blob 强一致读取（`consistency:"strong"`，刚写完立即可读）与单段 Range `206/416`（iOS Safari/WebKit 媒体要求），并固定 EdgeOne 依赖版本。Node 路由改用受支持的 `.in()` 双查询；新增零依赖契约测试 `npm run test:clip`（17 项通过）与 pytest 第 10 节 4 项回归；Headless Chrome 159 + 本地镜像验证真实 `lamejs` MP3 切片 13.716s 可加载元数据/播放/seek。**Safari/WebKit 未实测；已推送并完成 EdgeOne 重新部署（HEAD 探针确认新 Node 路由生效），请在真实反馈页与 iPhone Safari 复验。** 详见 [CHANGELOG.md](./CHANGELOG.md) `[Unreleased]`。
  - 自动化测试（2026-12-27 修复后）：**`84 passed, 1 warning in 22.33s`**（本地 `.venv/bin/python -m pytest -q`；无 skip/xfail；新增切片播放修复 4 项与 Node 契约脚本运行，另含结果恢复/幂等重放/`ANALYSIS_RUNNING`/PG 往返/StepFun 长音频分流与总预算/分片总预算/MP3 格式/失败 net 诊断/`edgeone.json` 当前 schema 等回归）。上一轮 v1.1 为 56 passed（QA `65.65s` / 独立复跑 `62.24s`；`test_mvp_e2e.py` 16 项含 2 项真实 OMNI/TEXT live 闭环；`test_user_system.py` 40 项含 ADMIN_JZ 二步/登录守卫/迁移/超时/测试台 bypass 等）。**历史前端浏览器实测已完成**（真实 Chrome + 隔离副本/独立 DB：landing 三按钮、登录手势自动验证 + 本地校验 + 记住邮箱、两次真实 60 秒锁定与解锁、`ADMIN_JZ`+`ADMIN_TOKEN` 二步、注册深链/找回、游客 landing 进出、业务 401 回 landing 等；未入库、非仓库自动化）。**本轮真实浏览器断网恢复/504 UI、Safari/WebKit 与 EdgeOne 线上复验未实测，保持待补**，详见 [CHANGELOG.md](./CHANGELOG.md)。
- [ ] **阶段二：线上轻量化部署（`italk.junnianzheng.cc`）**：**代码与 SQL 迁移已就绪，待控制台创建/重新部署与端到端验证**。基于全球加速区（不含中国大陆）部署至腾讯云 EdgeOne Makers：Python 3.10 ASGI Cloud Functions（`cloud-functions/api/[[default]].py`，`edgeone.json` 按当前 schema 配置 `cloudFunctions.maxDuration=120` 与 `cloudFunctions.regions.overseas=["ap-singapore"]`）+ EdgeOne PostgreSQL（`ap-singapore`，HTTPS Data API + 16 个原子 RPC + 全表 RLS + `analysis_logs`/`analysis_results`，`migrations/`）+ EdgeOne Blob（Node Functions 桥接写入与鉴权直出，KV 不可用零影响）+ Resend REST API（`mail.italk.junnianzheng.cc`）+ 生产 `ADMIN_JZ`（`ITALK_ADMIN_JZ_BOOTSTRAP=1` + 强随机 `ADMIN_TOKEN` 二步）；提供 `POST /api/admin/diagnostics`（`X-Admin-Token`）用于 Phase 0 连通性探针。**本轮上线状态：切片播放修复已推送并完成 EdgeOne 重新部署（`HEAD /api/clips/*` 405→401 探针确认新 Node 路由生效）；其余待办：执行 `migrations/005_analysis_results.sql`、在真实反馈页确认两个播放器可播放、用 iPhone Safari 复验 Range，再用 `curl`/真机 Safari 对照 60s 断连来源。** 详见 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md) 第 4.2 节与 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) 第 15 节。

---

## 3. 快速开始（Stage 1 本地原型）

### 环境要求
- Python `3.11+`（推荐使用 [`uv`](https://docs.astral.sh/uv/)）
- **无需安装 `ffmpeg`**（前端通过 Web Audio API 直录 `16kHz / 16-bit / Mono` PCM WAV，后端完全使用 Python 标准库 `wave` + `numpy` 完成声学分析与自适应切片，直接兼容 EdgeOne Makers 云函数环境）

### 配置与启动

```powershell
# 1. 复制环境变量模板并填入模型密钥（.env 已忽略，切勿提交）
Copy-Item .env.example .env
#    .env.example 已包含本地 ITALK_* 默认值（ITALK_ENV=local、ALLOW_TEST_MODE=1、
#    DEV_ECHO_OTP=1、LOCAL_ADMIN_BOOTSTRAP=1、ADMIN_TOKEN 占位、三组随机密钥占位等）；
#    务必把 ITALK_SECRET_KEY / ITALK_GESTURE_PEPPER / ITALK_IP_HASH_SECRET 与
#    ADMIN_TOKEN 改成自己的随机串（本地 ADMIN_TOKEN 实际值只放本机 .env，不要写进文档/提交）。

# 2. 检查当前模型配置状态
uv run --python 3.11 python model_selection.py

# 3. 安装依赖并启动本地原型服务
cd prototype-py
uv sync --python 3.11
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```

国内网络可使用阿里云镜像安装 Python 依赖：

```powershell
$env:UV_INDEX_URL = "https://mirrors.aliyun.com/pypi/simple/"
uv sync --python 3.11
```

启动后在浏览器访问：
- **用户版界面**：`http://127.0.0.1:8765` —— 未登录先显示 **landing**（仅品牌 +「登录」「注册」「游客」三个按钮；`?invite=` 深链直达注册）；登录后进入完整移动端 3 分钟闭环（30s 热身 → 90s 实战 → 60s 切片反馈与微自省）。
- **管理台**：`http://127.0.0.1:8765/admin` —— 仅管理员会话可用（席位、审核、邀请码、报名开关、账号停用/启用、撤销会话、今日用量）。
- **测试模式**：`http://127.0.0.1:8765/test`（或 `/?test=1`）—— **需先用有效账号登录**（本地可用 `ADMIN_JZ`）；登录后测试台以沙盒账号 `test-sandbox-user` 运行。也可用 `$env:ITALK_TEST_MODE="1"` 默认开启入口，或在页面按 `Ctrl+Shift+T` / 连续点击「即席 iTALK」标题 5 次快速切换。`ITALK_ENV=production` 时测试模式与本地 ADMIN_JZ 后门强制关闭。
- **本地沙盒免登录（2027-01-01 新增）**：本地 `.env` 设 `ITALK_LOCAL_AUTO_LOGIN=1` 后，打开首页**直接进入主界面**（以 `test-sandbox-user` 沙盒身份运行，不写 `accounts`、不占席位）；「我的 → 账号」显示「本地沙盒」。点「退出登录」会回 landing 并显示「进入本地沙盒」按钮，点它即可再次进入。仅本地 SQLite 生效：`ITALK_ENV=production`、`ITALK_ALLOW_TEST_MODE=0` 或 PG 后端任一命中即强制无效，线上部署不受影响。
- **本地沙盒管理员**：本地 `.env` 再设 `ITALK_LOCAL_SANDBOX_ADMIN=1`，同一个 `sandbox@italk.local` 虚拟沙盒即具备管理员角色——主界面「我的 → 账号」显示「本地管理员 / 打开管理台」，点它或直接访问 `http://127.0.0.1:8765/admin` 即可用管理台（不必再走 `ADMIN_JZ` + `ADMIN_TOKEN` 二步）；不写 `accounts`、不占席位。护栏相同，线上部署不受影响。

### 本地用户系统体验（ADMIN_JZ + ADMIN_TOKEN、邀请码、dev OTP、游客）

1. **ADMIN_JZ 两步登录**：用 `.env.example` 的本地默认启动（`ITALK_ALLOW_TEST_MODE=1`、`ITALK_DEV_ECHO_OTP=1`、`ITALK_LOCAL_ADMIN_BOOTSTRAP=1`，并在本机 `.env` 设置 `ADMIN_TOKEN`）→ 打开首页 landing →「登录」→ 账号填 `ADMIN_JZ` → 画**固定 Z 字形手势**（依次连接 `1→2→3→5→7→8→9`）→ 进入「管理员验证」页 → 输入本机 `.env` 中的 `ADMIN_TOKEN` → 进入应用（「我的 → 账号」可「打开管理台」）。
   - 没有“首次设置 ADMIN 手势”流程（旧接口已删除）；`ITALK_LOCAL_ADMIN_BOOTSTRAP=1` 启动时自动创建 `ADMIN_JZ`、把旧 `ADMIN` 就地迁移、并每次重写固定 Z 手势。
   - 若 `.env` 未配置 `ADMIN_TOKEN`，正确手势也会提示二步验证未配置（`503 ADMIN_TOKEN_UNCONFIGURED`）。
   - 本地辅助（在 `prototype-py/` 下）：`uv run python scripts/local_admin.py status`（查看 ADMIN_JZ 与 ADMIN_TOKEN 是否已配置，不打印值）、`seed`、`reset-gesture`（把 ADMIN_JZ 手势重写为固定 Z，**不是清空**）、`reset-guest`（清空游客记录与同 IP 频控以便重测游客）。
2. **生成邀请码**：以 `ADMIN_JZ` 两步登录后进入 `/admin` →「邀请码」填写有效天数（1–365，留空永不过期）→「生成 / 轮换邀请码」→ 立即复制**只显示一次**的 `ITALK-…` 明文。默认新库关闭报名，轮换后自动开启；也可用「开放报名」开关控制。旧码在轮换后立即失效。
3. **dev OTP 注册**：用另一个浏览器/隐身窗口打开首页（避免复用同一设备 Cookie）→ landing「注册」（或带 `?invite=` 的链接直达）→ 填邀请码 + 邮箱 →「发送验证码」→ 页面显示「开发模式验证码：XXXXXX」（`ITALK_DEV_ECHO_OTP=1` 且 `ITALK_ALLOW_TEST_MODE=1` 时才回显，生产不支持）→ 填验证码 → 连画两次一致的手势 → 提交。成功即登录；若与同 IP 24 小时内已有注册，会进入「名额审核中」，需管理员在 `/admin`「待审核队列」通过。
4. **登录 / 找回手势**：landing「登录」→ 账号填注册邮箱（或 `ADMIN_JZ`）→ 画手势；**登录页无登录按钮，画完（≥4 点）即自动验证**。可选勾选「记住邮箱」（仅成功登录后记住邮箱，不记 `ADMIN_JZ`）。**第 1 次失败提示 `LOGIN_FAILED`，第 2 次失败锁定 60 秒（`LOGIN_LOCKED` + 倒计时，期间手势盘禁用）**，60 秒后可重画；旧“5 次/15 分钟”与 `GESTURE_LOCKED` 已废止。忘记手势 →「找回手势」：普通用户用注册邮箱收验证码重设，成功后旧会话全部失效并直接登录；**管理员账号不支持邮箱 OTP 重置**。
5. **游客试玩**：landing 点「游客」直接进入（30 秒热身不录音 → 90 秒实战录音 → 本机内存完整回放）；结束可「注册」或「返回首页」（回 landing）；无 AI 评分/切片、音频不上传不保存、不占 20 席；同一设备仅一次（刷新即算已用；清 Cookie 可绕过，属已知边界），同 IP 每日默认 5 次。
6. **快速验证接口**：`GET /api/auth/session`、`GET /api/trial/status`、`GET /api/guest/status`、`POST /api/auth/admin/verify-token` 等公开接口无需登录；`GET /api/bootstrap` 未登录返回 `401 AUTH_REQUIRED`；旧 `POST /api/auth/admin/first-gesture` 已删除（404）。完整 API、错误码、限额与验收清单见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md)；更细的 curl 示例见其第 14 节。

> 本地运行时数据（SQLite、切片音频）位于 `prototype-py/data/`，已被 `.gitignore` 忽略；旧库会在启动时自动补建新表（含 `login_guards`）并保留既有 `profiles` / `practice_sessions` 数据，旧 `ADMIN` 账号会自动迁移为 `ADMIN_JZ`。

### 运行自动化验证

```powershell
cd prototype-py
uv run pytest                               # 全量回归（含用户系统与 live API 闭环；本轮 84 项）
uv run pytest -v -s tests/test_mvp_e2e.py   # 仅既有 E2E（需模型密钥可用）
uv run pytest -v tests/test_user_system.py  # 仅用户系统 / 游客 / 限流 / 管理 API（不依赖真实模型）
```

> 若本机 `uv` 不可用，可用项目虚拟环境：`prototype-py/.venv/bin/python -m pytest tests -q`。`tests/conftest.py` 会为测试设置独立的 `ITALK_*`/`ADMIN_TOKEN` 基线与临时 SQLite，不污染本地数据与 `.env`。本轮（2026-12-27 切片播放修复 + 断连恢复/ASR 修复）结果：**84 passed, 1 warning in 22.33s**（无 skip/xfail；含新增 4 项与 `scripts/test_clip_handler.mjs` 的 Node 契约测试，Node 缺失时该 1 项会 skip）。另可单独运行 `npm run test:clip`（零依赖，17 项通过）。历史 UX v1.1 结果为 56 passed（QA `65.65s` / 独立复跑 `62.24s`；pytest 中 60 秒锁到期用 SQL 置过期模拟）；历史前端浏览器实测已完成（真实 Chrome + 隔离副本：真实等待两次 60 秒锁定与解锁、ADMIN_TOKEN 二步、landing/记住邮箱/游客/会话过期等；未入库、非仓库自动化）。本轮真实浏览器断网恢复/504 UI、Safari/WebKit 与 EdgeOne 线上复验尚未执行。详见 [CHANGELOG.md](./CHANGELOG.md)。

---

## 4. 文档维护机制摘要

为防止“代码跑在前面、文档停在昨天”，本项目采用**“变更即同步（Docs-as-Code）”**机制（完整规范见 [AGENTS.md](./AGENTS.md)）：

1. **同 PR / 同 Commit 同步**：功能或配置改动与对应文档更新在同一次提交中完成，不拖延到“以后补文档”。
2. **变更触发矩阵**：
   - 改模型/环境变量/AI 管线/DSP/数据库 → 同步更新 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)
   - 改 `auth.py` 或用户/游客/名额/限额/并发预算逻辑 → 同步更新 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) 与 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)
   - 改 UI 样式令牌/页面结构/交互流程 → 同步更新 [design.md](./design.md)（重大改版同步更新 Figma）
   - 改训练模块/玩法规则/产品红线 → 同步更新 [iTALK_MVP.md](./iTALK_MVP.md) 与 [iTALK_Training_Methods_DB.md](./iTALK_Training_Methods_DB.md)
   - 任何可感知的新增、修复或验证里程碑 → 追加条目至 [CHANGELOG.md](./CHANGELOG.md)，并更新本文件“当前项目进度总览”
3. **头部元信息约束**：每个核心设计/架构文档顶部保留 `最后更新` 与 `关联文档`，便于快速识别过期内容。
