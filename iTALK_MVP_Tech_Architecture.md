# 即席（iTALK）MVP 技术架构文档

> **文档角色**：技术架构与模型接入单一事实源（SSOT） | **最后更新**：`2027-01-01` | **状态**：`Stage 1 已去 ffmpeg、完成音文自适应切片、双语题库、28项成就树与原创徽章、道具经济体系；v1 用户系统（20席邀请制/手势/游客/attempt-并发槽-日预算-100s 超时）已落地本地 SQLite 原型；UX 迭代 v1.1：极简 landing、手势即验、2 次/60 秒登录锁（LOGIN_LOCKED）、ADMIN_JZ 固定 Z 手势 + ADMIN_TOKEN 二步验证；2026-12-27 修复线上音频切片播放（`/api/clips` Node 路由改用 `.in()` 双查询、Blob 强一致读取、单段 Range 206/416）；2026-12-28 优化「我的」页切换与 /api/bootstrap PG 并发读取（先读后建跳过冗余 upsert、6 路并发拉取并复用 practice_sessions 计算 completed_today）`  
> **关联文档**：[项目总览](./README.md) | [MVP 产品文档](./iTALK_MVP.md) | [用户系统设计（SSOT）](./iTALK_User_System_Design.md) | [训练方法数据库](./iTALK_Training_Methods_DB.md) | [成就树系统](./iTALK_Achievement_System_Design.md) | [评分与等级系统](./iTALK_Scoring_XP_Level_Design.md) | [道具与能量系统](./iTALK_Economy_Items_Energy_Design.md) | [界面设计规范](./design.md) | [模型配置](./model_selection.py) | [变更日志](./CHANGELOG.md)  
> **架构定位**：以**最低研发与运维成本**快速上线并验证“3 分钟每日闭环”留存假设，基于当前实际可用的三段式模型配置（`ASR` / `OMNI` / `TEXT`）实现阶段一本地原型全链路闭环，同时保证后端 API 彻底解耦，为后续平滑扩展至 **EdgeOne Pages 全栈部署** 与 **iOS / Android 完整版 App** 留出清晰接口。

---

## 1. 核心架构目标与技术约束

结合产品文档中的业务闭环，本架构必须同时满足以下 5 项硬约束：

1. **端到端低延迟**：30 秒破冰结束须在 **1~3 秒内** 触发瞬时正反馈；90 秒实战提交后须在 **3~6 秒内** 展示 4 项量化指标与 2 段切片。
2. **绝不丢失口语填充词**：语音转写阶段必须关闭“口语顺滑 / 过滤语气词”（或通过 Prompt 强制逐字保真），完整保留 `um / uh / 那个 / 然后 / 就是 / 嗯` 及其句段/词级时间戳，否则流畅度评估失效。
3. **声文双维融合**：纯文本 LLM 无法直接感知音高与停顿物理量，必须结合 **轻量声学 DSP（VAD 静音段 + 基频 F0 + RMS 能量动态）** 与 **原生多模态音频模型（`qwen3.8-omni-flash`）** 补齐声音活力、真诚度与情绪感染力。
4. **自适应精准切片与音文对齐**：高光切片与优化切片不再强制拉齐 10 秒，而是以完整语义句为单位自然伸缩；结合双语音节时长映射、纯有效语音 VAD 时间轴（跳过句间停顿）、实测停顿谷底吸附（`pause_gaps >= 180ms`）与纯 Python `wave` 帧精确裁剪（`15ms` 淡入淡出防爆音），确保播放音频与展示转录文字 1:1 吻合且彻底摆脱 `ffmpeg` 外部二进制依赖。
5. **模型可用性弹性路由与成本控制**：严格以 `.env` 与 `model_selection.py` 为唯一配置源，支持 **StepFun 专用 ASR** 与 **`qwen3.8-omni-flash` 原生音频直通模式** 自动切换，确保在 `ASR_API_KEY` 尚未配置时阶段一本地原型仍可 100% 跑通真实录音闭环，且单次推理成本可控。

---

## 2. 最新模型 API 可用性与总体技术栈选型

### 2.1 当前实测模型 API 可用性矩阵（对齐 `.env` 与 `model_selection.py`）

> 以下状态基于当前工作区 `.env`、`model_selection.py` 配置及本地接口连通性实测结果更新：

| 配置段 | 模型名称 | 接口地址与形态 | 当前密钥状态 | 实测可用性与工程适配要点 |
| :--- | :--- | :--- | :--- | :--- |
| **`[ASR]`** | **`stepaudio-2.5-asr`**（StepFun） | `POST https://api.stepfun.com/v1/audio/transcriptions`<br>（multipart 上传音频，`response_format="json"`，返回 `{"text": "..."}`） | ✅ **已配置并实测可用** | 实测 13.2s 中文绕口令 **`1429ms`**（`嗯/那个/然后/嗯` 逐字 100% 保留）、10.2s 英文 **`655ms`**（`Um/basically/ah/like` 全保留）；启用后默认跳过 OMNI 二次音频听觉上传（`ITALK_OMNI_VOCAL_DIAG=0`），由本地 DSP 锚定声音活力；单次尝试总预算默认 `30s`（`ITALK_STEPFUN_TOTAL_TIMEOUT_S`），长音频失败后直接走停顿分片 OMNI（见 2.1 回退策略）。 |
| **`[OMNI]`** | **`qwen3.8-omni-flash`** | `POST https://openclaw.sany.com.cn/v1/chat/completions`<br>（OpenAI 兼容多模态 Chat Completions） | ✅ **已配置并实测可用** | ① **实测关键约束**：`input_audio.data` 必须传入 Data URI 格式（`data:audio/wav;base64,<b64>`，`format: "wav"`），裸 base64 会返回 `404`；<br>② 属于推理增强模型，响应包含 `reasoning_content` 与 `content`，需预留充足 `max_tokens`（≥ 1500）；<br>③ **中英双语实测表现**：英文绕口令（16 词）与 28s 英文即兴汇报（74 词）均达成 **100% 逐词准确与 100% 填充词保留**（`um/uh/like/you know` 零丢失）；但听觉情绪诊断存在一定语义先验，需与本地 DSP 物理特征联合锚定；<br>④ **双重职责**：当 `ASR_API_KEY` 为空时，自动承担逐字保真转写 + 原生语气/真诚度诊断；`ASR_API_KEY` 就绪后，专注高阶关卡的原生听觉评估。 |
| **`[TEXT]`** | **`deepseek-v4.1-flash`** | `POST https://openclaw.sany.com.cn/v1/chat/completions`<br>（OpenAI 兼容文本 Chat Completions） | ✅ **已配置并实测可用** | ① 支持 `response_format: {"type": "json_object"}` 严格 JSON 输出；<br>② **实测关键约束**：模型默认输出 `reasoning_content` 再输出 `content`，若 `max_tokens` 过小（如 50）会导致 `content` 为空，业务调用统一设置 `max_tokens ≥ 1500`；<br>③ 负责 WSN/PSB/PPF 结构拆解、BLUF 前 10 秒切题检查、预先道歉复核、4 维评分、切片句号选择、精简改写示范与周报总结。 |

#### 双通道 ASR 弹性路由策略（`ASRAdapter`）

```text
浏览器 Web Audio (AudioWorklet + OfflineAudioContext) 直录 16kHz / 16bit / Mono WAV
   │  （30s ≈ 960KB，90s ≈ 2.88MB，满足 EdgeOne Cloud Functions 6MB 请求体上限）
   ├─► 后端纯 Python `wave` + `numpy` 零依赖归一化校验（已标准 16kHz Mono 则 0ms 直通）
   ├─► 本地声学 DSP 计算：VAD 语音段、细粒度停顿谷底 (>=180ms)、静音段 (>=300ms)、YIN 基频 F0、RMS 动态方差
   │
   ├── 若 ASR_API_KEY 已配置 ──► 调用 StepFun `stepaudio-2.5-asr` (/audio/transcriptions) 获取带时间戳转写
   │                              + 可选并行调用 `qwen3.8-omni-flash` 做原生语气/感染力诊断
   │
   └── 若 ASR_API_KEY 未配置 ──► 自动降级/直通 `qwen3.8-omni-flash` (data:audio/wav;base64,...)
                                  单次多模态调用产出：逐字保真转写（保留填充词）+ 分句粗时间戳 + 原生语气活力诊断
                                  再结合双语音节权重与 VAD 有效语音停顿谷底做单调对齐，保证音文精准匹配
```

#### StepFun 失败回退与超时预算（2026-12-27 线上观测修复）

- **实测异常**（practice/M09，约 `50.2s` 录音，MP3 压缩已生效）：StepFun 出现 **`ReadTimeout 38273ms`**（≈ 读阶段等待 25s + 之前 tcp/tls/上传约 13.3s；当时失败日志尚无净分阶段字段），随后整段 OMNI 回退又出现 **`WriteTimeout 21312ms`**（≈ write 20s + 约 1.3s 其他开销，明确指向整段 base64 请求体写入未完成），ASR 主路径共 `59.6s`；命中完整性门后分片并发 OMNI 重试 **`+19.2s`**，总 ASR `78.8s`、整请求 `85.0s`。同一时段前两条 warmup 的 StepFun 调用分别 `2.8s/3.2s` 成功（38KB 上传），说明 StepFun 密钥/协议/服务整体可用，且 warmup（`need_vocal_diag=False`）成功后本就不调用 OMNI；两个不同上游在短时间内分别卡在读/写阶段，**更可能是当时函数出网/上传链路拥塞或慢速**（不能排除服务端背压，现有证据无法进一步区分）。`ReadTimeout`/`WriteTimeout` 是超时预算耗尽，**不是模型计算耗时**。
- **修复后的策略**（`ai_clients.transcribe_and_listen` + `evaluator.evaluate_practice`）：
  1. StepFun 单次调用用 `asyncio.wait_for` 加**总预算**（`ITALK_STEPFUN_TOTAL_TIMEOUT_S`，默认 `30s`），不再让 connect/write/read 分阶段超时叠加到近 40s。
  2. 实战路径当音频时长超过 `ITALK_OMNI_FULL_FALLBACK_MAX_S`（默认 `34s`，单个 chunk 上限）且 StepFun 失败时，**跳过整段 OMNI base64 上传**，直接让既有 Layer 3 按真实停顿切分为 2~4 段并发 OMNI 转写；短音频仍保留整段 OMNI + `vocal_diag` 回退。长音频跳过整段 OMNI 时 `vocal_diag` 缺失，`rule_vocal` 自动改用本地 DSP 物理特征锚定，不影响评分闭环。
  3. 失败诊断在 `diag_line` / `analysis_logs.error_msg` 中补充 `tcp/tls/up/ttfb/rd` 分阶段耗时；`_PhaseTimer.finalize_open()` 会在超时/取消时关闭未完成的 span，避免只看到 `ReadTimeout` 却不知道卡在上传还是等响应。`error_msg` 存储上限放宽至 `480` 字符，`/admin` 表格显示前 240 字符并提供完整 `title` tooltip。
  4. 分片复用既有 `split_wav_on_pauses` / `transcribe_wav_chunked_omni`（并发上限 3）；MP3 采用帧边界零重编码切片，WAV 采用纯 Python 切片。`transcribe_chunk_omni` 也加单次总预算 `ITALK_OMNI_CHUNK_TOTAL_TIMEOUT_S=30` 与 `_PhaseTimer/net` 诊断；失败 chunk 汇总写入 `asr_meta.retry_failed_chunks` 与 `diag_line`。
  5. **防退化护栏**：`transcribe_and_listen(duration_hint_s=acoustics.duration_ms/1000)` 与分片器共用同一时长源；若仍出现单 chunk，`_force_bisect_audio()` 在真实音频中点强制二分，绝不让 `skip_full_omni` 退化为整段 OMNI；`skip_full_omni` 且空转写时强制命中 Layer 3（即使 VAD 有效语音 <3s）。整段 OMNI 回退的 `input_audio.format` 改用 `am["format"]`（修复 MP3 被硬编码 `"wav"` 的问题）；`engine_used` 保持 `"fallback"`，避免 StepFun 超时样本污染 OMNI 延迟校准。原「稀疏转写 / 截断 / 单句塌缩」完整性门与 Layer 4 切片护栏保持不变。

### 2.2 MVP 及未来演进技术栈总览

| 层级 | 阶段一：本地原型验证（当前） | 阶段二：Web 轻量化线上版 | 未来完整版演进（App 完整版） | 选型理由 |
| :--- | :--- | :--- | :--- | :--- |
| **前端应用** | **Mobile-First Web PWA**（单页移动端原型，由本地 FastAPI 静态托管，支持 390px 移动视口与桌面手机预览框） | **React / Next.js + TypeScript + Tailwind CSS (PWA)** | **Turborepo Monorepo**：Web 轻量化版 + **Expo (React Native)** iOS/Android 原生壳 | 第一阶段零构建依赖快速验证 3 分钟完整交互；样式令牌统一沉淀于 `design.md`，平滑迁移至 React/RN |
| **音频采集与 DSP** | 浏览器 `AudioWorklet`（`pcm-recorder-worklet.js`，含 `ScriptProcessor` 兜底）+ `OfflineAudioContext` 直录 **16kHz Mono WAV**；后端纯 Python `wave` + `numpy` 声学分析与帧精确 WAV 切片（**零 `ffmpeg` 依赖**） | 同左（完全复用，直接跑在 EdgeOne Makers Cloud Functions，无需额外系统二进制） | `expo-audio` / 原生 AudioEngine + 硬件回声消除（AEC） | 彻底消除浏览器容器差异（WebM/MP4）与云函数缺失 `ffmpeg` 的部署障碍，90s WAV 仅 `2.88MB`（远低于 `6MB` 上限） |
| **后端服务** | **本地 Python 3.11 + FastAPI + Uvicorn**（`prototype-py/`，通过 `uv` 管理环境） | **腾讯云 EdgeOne Makers Cloud Functions（Python 3.10 ASGI `[[default]].py` + Node Blob 函数）** | 独立容器网关 / Serverless | 阶段一本地毫秒级调试 Prompt、DSP 与真实录音；阶段二部署代码与 SQL 迁移已就绪，待控制台实测 |
| **数据持久化** | **本地 SQLite（`prototype-py/data/italk.db`）** + 本地切片文件目录 | **EdgeOne Makers PostgreSQL（`ap-singapore`，HTTPS Data API + 16 个 `plpgsql` RPC + 全表 RLS）** + **EdgeOne Blob（`@edgeone/pages-blob`）** | 同上 + CDN 加速 | KV 不可用零影响；全部 20 张表 1:1 映射（含 `analysis_logs` / `analysis_results`），音频切片走 Node Function 桥接与直出 |
| **用户系统与访问控制（v1）** | **本地 SQLite + Cookie 会话**：`auth.py`、`llm_guard.py`、`mailer.py`（dev echo / Resend / SMTP）；详见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) | **EdgeOne PostgreSQL + Resend REST API（`mail.italk.junnianzheng.cc`）+ 生产 `ADMIN_JZ`（`ITALK_ADMIN_JZ_BOOTSTRAP=1` + 强随机 `ADMIN_TOKEN`）** | 独立容器网关 / Serverless + 统一账号体系 | 本地与线上共用同一套 FastAPI 业务逻辑，存储与邮件自动切换 |
| **语音识别 (ASR)** | `ASRAdapter`：优先 **`stepaudio-2.5-asr`**，当前自动直通 **`qwen3.8-omni-flash`** | **`stepaudio-2.5-asr`**（填入密钥即生效） | 同上（高并发可切私有化 `FunASR`） | 不因单一密钥缺位阻塞开发，同时保留专用 ASR 扩展位 |
| **多模态音频诊断 (OMNI)** | **`qwen3.8-omni-flash`**（`OMNI_BASE_URL`） | **`qwen3.8-omni-flash`** | 同上 | 已实测可用，在阶段一即解锁原生听觉语气/真诚度评估能力 |
| **文本评估 LLM (TEXT)** | **`deepseek-v4.1-flash`**（`TEXT_BASE_URL`） | **`deepseek-v4.1-flash`** | 同上 | 已实测可用，支持严格 JSON 输出，逻辑结构拆解锐利、成本低 |
| **打断语音提示 (TTS)** | M19 打断插话沿用浏览器原生 `Web Speech API`（按中/英题面自动切 `zh-CN`/`en-US`）+ 视觉高亮卡；反馈页优化示范暂下线 TTS 播报，仅提供优化逐字稿（待后续接入高质量 TTS 模型恢复） | 预生成静态音频文件（M19 插话音频）+ 云端高质量示范 TTS | 流式 TTS 实时语音合成 | 避免浏览器机械朗读破坏切片复盘听感，保留 M19 即时打断沉浸感 |

### 2.3 仓库目录规划

```text
iTALK_app/
├── README.md                     # 项目入口总览、SSOT 文档索引与快速启动指南
├── AGENTS.md                     # AI 协作规范与 Docs-as-Code 文档同步触发矩阵
├── CHANGELOG.md                  # 版本里程碑与验证变更日志
├── .env                          # 本地模型密钥与 ITALK_* 配置（已 gitignore）
├── .env.example                  # 环境变量模板（[ASR] / [OMNI] / [TEXT] + 本地 ITALK_* 用户系统默认值）
├── model_selection.py            # 统一模型配置加载器（唯一模型配置源）
├── iTALK_MVP.md                  # MVP 产品文档
├── iTALK_User_System_Design.md   # 用户系统 SSOT（角色/邀请制/手势/游客/ADMIN/限额/表/API/env/验收）
├── iTALK_MVP_Tech_Architecture.md# 本文档（技术架构与实测 API 契约）
├── iTALK_Training_Methods_DB.md  # 32 项训练方法原子库
├── design.md                     # 移动端 UI/UX 设计系统规范（同步 Figma 设计稿；v3.6 landing/手势即验/ADMIN_TOKEN 二步）
├── prototype-py/                 # [阶段一] 本地全功能原型（FastAPI + DSP + Mobile Web UI + 用户系统）
│   ├── pyproject.toml            # Python 依赖定义（fastapi, uvicorn, httpx, numpy, python-multipart）
│   ├── app/
│   │   ├── main.py               # FastAPI 入口、鉴权依赖、Auth/Admin/Guest/业务路由、/admin 与 /api/clips
│   │   ├── db.py                 # SQLite 持久化（原有 6 表 + 用户系统 12 表、幂等迁移、原子写入）
│   │   ├── auth.py               # 账号 / 9 宫格手势 PBKDF2 / 邮箱 OTP / 会话 / 20 席 / 游客 / 管理员 / 频控
│   │   ├── llm_guard.py          # attempt 生命周期 / 全局 LLM 并发槽 / 每日预算 / 每用户日上限
│   │   ├── mailer.py             # 验证码投递（本地 dev echo + 可选 SMTP；腾讯云 SES 待接）
│   │   ├── errors.py             # ApiError → {detail, code} + Retry-After
│   │   ├── curriculum.py         # 每日 3 分钟预设组合与 M01/M02/M24/M06/M07/M09/M10/M19 题库
│   │   ├── audio_dsp.py          # 纯 Python wave WAV 归一化、VAD 静音/停顿谷底检测、YIN 基频 F0、RMS 能量与帧精确 WAV 切片
│   │   ├── ai_clients.py         # 对接 model_selection.py：ASRAdapter / OMNI / TEXT 调用、兜底容错与 token 用量记账
│   │   ├── evaluator.py          # 规则初筛 + 声文融合评估与音文自适应对齐管线；切片 URL 改为 /api/clips/<file>
│   │   ├── test_support.py       # 测试模式后端支持（WAV 语音合成、沙盒场景预设与零 API UI 预览）
│   │   └── static/               # 移动端 Web 界面（app.js + auth.js/auth.css + admin.html/admin.js/admin.css + test-mode.*）
│   ├── scripts/
│   │   └── local_admin.py        # 本地 ADMIN_JZ 辅助（status / seed / reset-gesture 重写固定 Z / reset-guest）
│   ├── tests/                    # 自动化测试（test_mvp_e2e.py + test_user_system.py + test_edgeone_migration.py + conftest/qa_helpers；2026-12-27 修复后共 84 项；另有 scripts/test_clip_handler.mjs 零依赖 Node 契约测试）
│   └── data/                     # 运行时 SQLite 数据库与自适应 .wav 音频切片（已忽略不提交）
├── apps/                         # [阶段二预留] Next.js PWA / Expo RN
├── migrations/                   # [阶段二] EdgeOne Makers PostgreSQL 迁移脚本（001_init_pg.sql + 002_rpc_functions.sql + 003/004/005 增量）
├── cloud-functions/              # [阶段二] EdgeOne Functions（api/[[default]].py ASGI、api/clips/[filename].js Blob直出、_internal/blob.js 内部桥接）
├── scripts/build_edgeone.mjs     # [阶段二] 静态构建脚本（复制 prototype-py/app/static -> dist/）
├── edgeone.json                  # [阶段二] EdgeOne 部署配置（cloudFunctions.maxDuration=120、cloudFunctions.regions.overseas=["ap-singapore"]、rewrite /admin、安全响应头）
├── package.json                  # [阶段二] Node Function 依赖（@edgeone/makers-pg、@edgeone/pages-blob）
└── requirements.txt              # [阶段二] Python 3.10 云函数依赖清单
```

---

## 3. 系统总体架构与核心数据流

### 3.1 总体架构图

```mermaid
flowchart TD
    User["移动端 Web MVP（landing + AudioWorklet 直录 16kHz WAV）"] -->|"0. landing → 登录/注册/游客；登录 = 9 宫格手势即验（2 次/60 秒锁）；管理员 = ADMIN_JZ 固定 Z + ADMIN_TOKEN 二步；注册/找回 = 邮箱 OTP"| Auth["用户系统 auth.py / mailer.py（SQLite：accounts · auth_sessions · email_otps · trial_seats · guest_trials · login_guards）"]
    Auth -->|"1. 活动会话 Cookie（italk_session）→ user_id；游客另走 /api/guest/*（零 LLM、零上传）"| API["本地 FastAPI / 未来 EdgeOne Cloud Functions"]
    User -->|"1b. 16kHz Mono WAV + 交互事件时间戳 + attempt_id"| API
    API -->|"1c. attempt claim · 并发槽 llm_slots（默认2）· 日预算 llm_usage_daily（60）· 每用户日上限（8）· 100s 超时"| Guard["配额与并发护栏 llm_guard.py"]
    Guard -->|"2. 准入后：纯 Python wave 归一化 + VAD/F0/RMS 声学分析"| DSP["Python 声学 DSP 引擎 (Ground Truth)"]
    API -->|"3a. ASR_API_KEY 已配置"| ASR["StepFun stepaudio-2.5-asr (/audio/transcriptions)"]
    API -->|"3b. 原生音频直通 / 语气感染力诊断"| OMNI["qwen3.8-omni-flash (data:audio/wav;base64)"]
    DSP -->|"有效语音轴 + 停顿谷底对齐 (±450ms)"| Eval["规则初筛 + 声文融合评估器"]
    ASR --> Eval
    OMNI --> Eval
    Eval -->|"4. 结构/气场/4维评分 + 句号索引 + 改写示范"| TEXT["deepseek-v4.1-flash (JSON Mode)"]
    TEXT -->|"5. 完整语义句自适应裁剪 2 段 .wav 切片 (wave)"| Clip["本地切片目录 / 未来 COS & Blob"]
    Eval -->|"6. 写入练习记录 / 打卡连胜 / 能力雷达 / 周报"| DB["本地 SQLite / 未来 EdgeOne PostgreSQL"]
    Clip -->|"7. GET /api/clips/{file}：活动会话 + 仅本人可取（校验 practice_sessions 归属）"| User
```

> **v1 用户系统（2026-12-27）在入口增加的内容**：landing（仅「登录 / 注册 / 游客」）→ 登录（账号 + 邮箱/`ADMIN_JZ` + 记住邮箱 + 9 宫格手势即验；2 次失败/60 秒 `LOGIN_LOCKED`；`?invite=` 直达注册）→ 管理员 `ADMIN_JZ` 固定 Z 手势 + `POST /api/auth/admin/verify-token` 的 `ADMIN_TOKEN` 二步（不设会话 Cookie 的 challenge 阶段）；注册/找回 = 邮箱 OTP；20 席邀请码与 `pending_review` 审核；游客（`/api/guest/*`，零 LLM/零上传/本地回放）；`practice/start` 的 attempt、全局并发槽、每日预算、每用户日上限与 100s 整请求超时。旧 `/clips/*` 静态挂载移除，切片统一由 `GET /api/clips/{filename}` 鉴权下发。完整规则、表结构、API、错误码与 env 见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md)（本文档不重复）。

### 3.2 “90 秒即兴实战 + 60 秒 AI 切片反馈”核心时序图

```mermaid
sequenceDiagram
    autonumber
    participant U as 移动端前端 (Web Audio AudioWorklet)
    participant B as FastAPI 后端 (prototype-py)
    participant D as 纯 Python 声学 DSP (wave + numpy)
    participant O as ASRAdapter (StepFun / qwen3.8-omni-flash)
    participant T as TEXT LLM (deepseek-v4.1-flash)
    participant S as 存储 (SQLite + .wav 切片)

    U->>U: 90秒直录 16kHz WAV（M10 35s 突发词 / M19 32s 语音插话）
    U->>B: POST /api/practice/analyze (16kHz WAV + mode + payload + events)
    B->>D: wave 归一化校验 + 提取 VAD 语音/停顿谷底、F0 IQR、RMS 动态
    D-->>B: 返回有效发声段、停顿谷底表、基频起伏评级
    B->>O: 发送 WAV（优先 StepFun ASR；未配密钥时直通 qwen3.8-omni-flash）
    O-->>B: 返回保留填充词的逐字转写 + 分句粗时间戳（+ 原生语气活力评语）
    B->>B: 规则计算填充词、净语速、前15s预先道歉、有效语音轴句段对齐
    B->>T: 发送 [编号句子 + 声学指标 + 规则初筛 + 题型 Rubric] (max_tokens>=2200)
    T-->>B: 返回严格 JSON（4维评分 + 预先道歉复核 + highlight_ids + improve_ids + 改写示范）
    B->>D: 完整语义句自适应跨度 + 邻句防串音吸附 (±450ms) + wave 帧精确裁剪 .wav 切片
    B->>S: 持久化 session、更新连胜 Streak 与三维雷达 XP、丢弃 90s 原音
    B-->>U: 返回 4 维仪表盘 + 2 段自适应 .wav 切片 URL + 改写示范（端到端闭环）
```

> **v1 用户系统对该时序的前置约束（2026-12-27）**：① 用户须先完成登录（活动会话 Cookie）；② 点击开始时 `POST /api/practice/start` 原子扣 5 能量并返回 `attempt_id` 与过期时间（15 分钟）；③ `POST /api/warmup/analyze`、`POST /api/practice/analyze` 的 multipart 必须带 `attempt_id`（普通账号；本地测试沙盒例外），warmup/practice 各只能 claim 一次且 practice 需先完成 warmup；④ 进入模型评估前依次经过 attempt claim → 全局并发槽 → 每用户日上限 → 每日预算，整请求 100 秒超时（超时 504 并释放 claim/槽位）；⑤ 切片 URL 为 `/api/clips/{filename}`，仅切片所属账号可取。失败/429 时前端保留录音并用同一 `attempt_id` 重试（504/429/网络错误）；完整细节见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) 第 9、11 节。

---

## 4. 双阶段开发与部署演进方案

### 4.1 阶段一（当前）：本地全功能原型开发与验证

在 `prototype-py/` 下使用 **Python 3.11 (`uv`) + FastAPI + SQLite + 移动端 Web UI** 完整跑通全部 MVP 业务闭环：
- **真模型接入**：直接复用根目录 `model_selection.py` 读取 `.env`，调用实测可用的 `qwen3.8-omni-flash`（多模态音频转写 + 语气诊断）与 `deepseek-v4.1-flash`（JSON 结构化评估），并在填入 `ASR_API_KEY` 后无缝启用 StepFun `stepaudio-2.5-asr`。
- **真声学 DSP 与纯 Python `wave` 切片**：彻底移除 `ffmpeg`，前端直录 16kHz 单声道 WAV，后端通过标准库 `wave` + `numpy` 完成 WAV 归一化、自适应噪声门限 VAD、细粒度停顿谷底（`>= 180ms`）、YIN 基频 `F0`、RMS 能量动态方差与自适应帧精确 `.wav` 切片裁剪（内置 `15ms` 淡入淡出防爆音）。
- **真全流程移动端 UI**：依据 `design.md` 与 Figma 设计稿实现完整移动端交互闭环：首页每日 3 分钟能量环 & 连胜 & 三维雷达 → 30 秒破冰（M01/M02/M24 三种均可练）→ 瞬时正反馈勋章 → 90 秒即兴实战（M06/M07/M09/M10/M19 五种模式全支持）→ 60 秒 AI 切片反馈（4 项指标 + 红牌检测 + 2 段原声切片播放器 + 改写示范）→ 20 秒微自省归档 → 周度 5 分钟成长对比卡。
- **本地用户系统 v1（2026-12-27）**：SQLite 账号/会话/OTP/席位/attempt/并发槽/日预算表、Cookie 会话、9 宫格手势 PBKDF2、20 席邀请制、游客一次 3 分钟（零 LLM/零上传/本地 Blob 回放）、本地 `ADMIN_JZ`（`ITALK_LOCAL_ADMIN_BOOTSTRAP=1` 自动 seed / 旧 `ADMIN` 迁移，固定 Z 手势）+ `ADMIN_TOKEN` 二步验证（`POST /api/auth/admin/verify-token`，5 分钟 HMAC challenge）与 `/admin` 管理台、`/api/clips` 归属鉴权、Origin 校验与安全响应头、100s 分析超时。**UX 迭代 v1.1（2026-12-27）**：极简 landing（登录/注册/游客）、登录页手势即验 + 记住邮箱、登录守卫 `login_guards`（2 次失败/60 秒 `LOGIN_LOCKED`，取代旧 5 次/15 分钟与 `GESTURE_LOCKED`）、`ADMIN_JZ` 固定 Z + `ADMIN_TOKEN` 二步、旧首次设置 ADMIN 手势接口删除。**本地默认 SQLite + 单进程；PG/EdgeOne/SES/COS 迁移脚本与适配层已就绪，线上部署状态与待复验项见第 4.2 节与 SSOT 第 15 节。**

### 4.2 阶段二（后续）：EdgeOne Makers（`italk.junnianzheng.cc`）全栈部署与约束适配

作为个人网站 `junnianzheng.cc` 的独立子应用项目部署于 **EdgeOne Makers**（自定义子域名 `italk.junnianzheng.cc`，与主站仓库及 `/api/*` 路由解耦）：

| EdgeOne Makers 能力项 | 免费版官方配额与限制 | 本项目架构适配策略 |
| :--- | :--- | :--- |
| **Cloud Functions** | 支持 Python 3.10 / Node 24；代码包 `≤ 128MB`；请求体 `≤ 6MB`；单请求最大执行时长（Maximum Duration）默认 `30s`，范围 `10–120s` | ① 后端已彻底去 `ffmpeg`，仅依赖标准库 `wave` + `numpy`，轻松落在 `128MB` 包体配额内；<br>② 浏览器直录并压缩 MP3（90s ≈ `360KB`），远低于 `6MB` 上限；<br>③ `edgeone.json` 采用 Makers 当前 schema：`cloudFunctions.maxDuration = 120` + `cloudFunctions.regions.overseas = ["ap-singapore"]`（旧 `cloudFunctions.python.maxDuration` / `overseasRegions` 仅为兼容映射并提示弃用；**根级 `overseasRegions` 非法/被忽略**）；后端整体预算 `ITALK_ANALYSIS_TIMEOUT_S=100s`，需低于函数上限并留出响应传输余量 |
| **请求超时与结果恢复（2026-12-27）** | 实测后端 85s 完成并落库，但前端约 61s 已 `Failed to fetch`；函数执行未在 60s 被杀死，原 `maxDuration=120` 本就合法；60s 更可能来自 iOS Safari/WebKit 默认请求超时或链路（待 curl/真机对照确认） | ① 按当前 schema 整理 `edgeone.json`（`maxDuration:120` + `regions.overseas`），消除根级无效字段；**不把 60s 归因于 maxDuration 配置**；② 后端保留 100s `asyncio.wait_for` → 504 并释放 claim/槽位；③ 结果按 `(attempt_id, kind)` 写入 `analysis_results`，新增 `GET /api/analysis/result` 供断连后自动轮询取回；④ 同一 attempt 的重复 analyze 请求在已完成时幂等返回已存结果（`X-Analysis-Replay: 1`），在运行中返回 `409 ANALYSIS_RUNNING`，不再丢失已完成评分 |
| **Edge Functions** | JS 运行时；代码包 `≤ 5MB`；CPU `≤ 200ms` | 可用于轻量鉴权、限流与同项目 Blob 预签名上传/读取桥接 |
| **自定义域名与地域** | 免费自动 SSL（浏览器麦克风强依赖 HTTPS）；全球可用区（不含中国大陆，无 ICP 备案） | 绑定子域名 `italk.junnianzheng.cc`；PostgreSQL 与海外函数区域统一选 `ap-singapore` |
| **PostgreSQL & Blob** | PostgreSQL 无 `postgres://` 直连串，仅提供 PostgREST 兼容 HTTPS Data API（免费版 100 MB）；Blob 仅提供 Node SDK `@edgeone/pages-blob`（单对象 ≤ 25 MB、总量 1 GB） | 新增 `pg_client.py` / `pg_db.py` / `pg_auth.py` / `pg_llm_guard.py` 与 `migrations/001_init_pg.sql` + `002_rpc_functions.sql`（20 表全开 RLS，含 `analysis_logs` / `analysis_results`，+ 16 个原子 RPC）；增量迁移 `003_analysis_logs.sql`、`004_asr_engine_setting.sql`、`005_analysis_results.sql`；新增 `storage.py` + `cloud-functions/_internal/blob.js`（写入桥接）+ `cloud-functions/api/clips/[filename].js`（鉴权直出）；KV 不可用零影响。**2026-12-27 播放器修复**：`@edgeone/makers-pg@0.0.2` 的 Query 没有 `.or()`，原归属校验调用致函数异常、播放器停在 `0:00/0:00`；Node 路由改用两次受支持的 `.in("highlight_clip_url"/"improve_clip_url", urls)` 并行查询；Blob 读取（Node 直出与桥接）统一 `consistency:"strong"` 绕过 CDN 读缓存；Node/Python Blob 回退/本地 FileResponse 均支持单段 Range（206/416）；`package.json` 固定 `@edgeone/makers-pg@0.0.2` / `@edgeone/pages-blob@0.0.21` 并新增 `npm run test:clip` |
| **用户系统迁移（代码就绪）** | 全量 12 张用户/配额表（含 `login_guards`）+ `POST /api/admin/diagnostics` 探针 | `ITALK_DB_BACKEND=pg` 自动走 PostgREST HTTPS Data API + `plpgsql` 原子 RPC（`FOR UPDATE SKIP LOCKED` 抢席/抢槽、固定窗口频控、2 次/60 秒登录锁、OTP 原子计数防回滚）；本地未配置时仍默认 SQLite |
| **邮件与生产管理员（代码就绪）** | `mailer.py` 接入 **Resend REST API**（`POST https://api.resend.com/emails`，强制带 `User-Agent`）；生产沿用 `ADMIN_JZ` 固定 Z + `ADMIN_TOKEN` 二步 | 邮件优先级：`dev_echo`（非生产）→ Resend（`RESEND_API_KEY` + `ITALK_MAIL_FROM`）→ SMTP 兜底；发信域推荐 `mail.italk.junnianzheng.cc`。`ITALK_ENV=production` 继续强关 `ITALK_LOCAL_ADMIN_BOOTSTRAP` / `/test` / `dev_code`，需显式 `ITALK_ADMIN_JZ_BOOTSTRAP=1` + 强随机 `ADMIN_TOKEN`（≥16 位非占位）方启用 `ADMIN_JZ` |

---

## 5. 核心业务模块技术实现拆解

### 5.1 浏览器直录 16kHz PCM WAV 跨端兼容架构（去 `ffmpeg`）

1. **端侧 Web Audio 统一采集与 MP3 压缩上传**：
   - 前端通过 `AudioWorkletNode`（`/static/pcm-recorder-worklet.js`，不可用时自动降级 `ScriptProcessorNode`）直接采集单声道 Float32 PCM 帧；M19 AI 插话期间暂停写入，天然避免 TTS 回声污染。
   - 停止录音时通过 `OfflineAudioContext` 重采样至 `16000 Hz`，先在无损 PCM 上运行纯 JS `analyzePcmAcoustics()` 产出 `acoustics_json`，再由自托管 `lamejs.min.js`（`58KB` gzipped）编码为 **16kHz / 32kbps CBR / Mono MP3** 上传（30s ≈ `120KB`、90s ≈ `360KB`，较 WAV 缩小 **8×**，编码失败自动兜底 WAV）。
2. **后端零 `ffmpeg` WAV/MP3 双格式支持与帧精确切片**：
   - `audio_dsp` 同时支持标准 16kHz PCM WAV（测试模式/向后兼容）与 CBR MP3：`parse_mp3_frames()` 纯 Python 解析 MPEG Layer 3 帧边界并实现零重编码 `slice_mp3_clip()`；StepFun（`audio/mpeg`）与 `qwen3.8-omni-flash`（`data:audio/mpeg;base64,...`, `format: "mp3"`）均已实测通过且填充词 100% 保留。

### 5.2 声学 DSP 引擎指标定义

针对 16kHz 单声道音频以 `20ms` 帧长（`10ms` 步长）滑动计算：

- **动态底噪估计与 VAD**：取音频能量下 15% 分位作为底噪基线，自适应阈值分割出语音活动段 `speech_segments` 与静音段 `silence_segments`（`≥ 300ms`）。
  - 产出：`duration_ms`、`effective_speech_ms`、`first_speech_latency_ms`、`valid_pause_ratio`（`0.5s~1.5s` 自然句间停顿占比）。
- **基频 `F0`（Pitch）估计**：在人声有效帧（`75Hz~400Hz`）上使用 **YIN 累积均值归一化差分函数（CMNDF）** 计算帧级 `F0`（避免普通自相关的倍频误判），输出聚合特征：
  - `f0_median_hz`、`f0_iqr_hz`（四分位距，衡量语调起伏度：`flat` / `balanced` / `high_tense`）、`f0_first_15s_ratio`（开场前 15 秒相对后段音高比值）。
- **能量动态 `rms_cv`**：人声帧 RMS 变异系数，与 `f0_iqr_hz` 及净语速共同量化 **“声音活力”**。

### 5.3 模块一：30 秒破冰（3 个训练）实现

| 训练项目 | 交互与采集机制 | AI / 算法判定方案 |
| :--- | :--- | :--- |
| **1. 指物乱叫** *(M01)* | 每 2.5s 闪现 1 张日常物品卡（共 10~12 词），记录每张卡出现时间戳，持续录音 | 本地 VAD 根据闪卡时间戳精准计算**平均反应延迟（ms）**；音频经 `ASRAdapter` 转写后，规则 + `deepseek-v4.1-flash` 判定无关度与是否陷入同类词定式，触发瞬时正反馈勋章 |
| **2. “落地收尾”朗读** *(M24)* | 展示 3~4 句极简日程/生活短句，用户逐句朗读并在句尾吐气停顿 ≥ 0.8s | **主判定由声学 VAD 即刻完成**：识别独立发声段数与句尾停顿时长；同步经 `ASRAdapter` 检测零填充词达成情况 |
| **3. 绕口令开嗓聚焦** *(M02)* | 1 句中等难度绕口令，30s 内连读 3 遍 | 音频经 `ASRAdapter` 转写后，与标准文本做字符/编辑距离相似度计算，直接给出**咬字清晰度百分比**与完成遍数 |

### 5.4 模块二：90 秒即兴实战与“伪实时”追问控场

- **M06 随机词盲盒演讲** & **M07 结构框架卡快答**（`WSN` / `PSB` / `PPF`）：
  - 5 秒读题倒计时后进入 90 秒录音（允许满 15 秒后提前提交便于快速练习与测试）；界面随进度轻量高亮 3 段结构路标，不强行打断。
- **M09 先热爱后姓名**（子模式 A）：
  - 90 秒内先讲热爱/现场观察再报姓名；结合 `qwen3.8-omni-flash` 原生听觉评估“热爱段”与“姓名段”的感染力变化。
- **M10 突发词接入**（子模式 B）：
  - 录音进行至设定时间点（默认第 40 秒，短测模式下支持按进度触发）前端弹出震动/高亮随机词（如`“咖啡杯”`），回传精确 `inject_at_ms`；后端重点评估注入窗口内是否自然融入该词。
- **M19 AI 打断控场**（子模式 C）：
  - 录音进行至第 38 秒时，前端暂停麦克风采集（避免回声）、通过 `Web Speech API` 朗读并大字展示挑剔插话（如*“等一下，我打断一下，你说的这个方案预算怎么解决？”*），记录 `interrupt_end_ms` 后自动恢复录音；后端评估插话后 15 秒内是否完成 **“肯定 + 提炼复述（Paraphrase）+ 拉回主线”**。

### 5.5 模块三：60 秒 AI 切片反馈与静音谷底吸附算法

#### 1. 四项量化指标的双维计算分工

| 指标 | 计算主体 | 算法 / Prompt 实现逻辑 |
| :--- | :--- | :--- |
| **1. 流畅度** | 规则 + DSP（确定性） | 双语填充词词典统计原始转写中的中文（`那个/然后/就是/其实/嗯/呃/怎么说`）与英文（`um/uh/er/like/you know/I mean/kind of/sort of/actually/basically`）频次；结合 VAD 有效停顿比例（`0.5s~1.5s`）加权计分 |
| **2. 结构分** | `deepseek-v4.1-flash` | 依据题型与框架卡，检查前 10~15 秒切题度（BLUF/降落伞切入）、三要素完整度与时间均衡度 |
| **3. 气场检测** | 规则初筛 + `deepseek-v4.1-flash` 复核 | 双语规则扫描前 15 秒是否命中“预先道歉”模式（中文 `没准备好/有点紧张/不好意思/瞎说`；英文 `sorry/apologize/nervous/didn't prepare/unprepared/winging it`），由 LLM 结合语境确认是否出示**红牌警告** |
| **4. 声音活力** | 本地 DSP + `qwen3.8-omni-flash` | 自动识别语种分流计算净语速（中文理想区 `165~255 字/分 (CPM)`，英文理想区 `115~185 词/分 (WPM)`），叠加 `f0_iqr_hz`、`rms_cv` 与多模态原生听觉评价 |

#### 2. 自适应音频切片与音文精准对齐算法

1. **三层音文时间戳对齐（`split_and_align_sentences`）**：
   - **通道 A（专用 ASR）**：当 `stepaudio-2.5-asr` 返回真实声学句段时间戳时直接采用。
   - **通道 B（OMNI + VAD 联合锚定）**：调用 `qwen3.8-omni-flash` 时告知音频精确总时长并请求分句粗时间戳（`segments: [{text, start_s, end_s}]`）；后端首先计算每句的**双语音节权重**（中文汉字/数字 = `1.0`、英文词按元音音节簇 × `0.85`），将其严格映射至**去除句间停顿后的纯有效语音累积时间轴**（`speech_segments`），仅当 OMNI 粗时间戳通过单调性、覆盖率与语速合理性校验时才以 `55%/45%` 融合，最后通过单调停顿谷底吸附把句界锁定到真实 `pause_gaps`（`>= 180ms`）停顿处，彻底解决思考停顿导致的时间戳整体偏移。
2. **完整语义句自适应跨度（`_select_adaptive_sentence_span`）**：
   - `deepseek-v4.1-flash` 仍只返回 `highlight_sentence_ids` 与 `improve_sentence_ids`，严禁编造秒数。
   - 后端将句号自动补齐为连续完整句区间，**取消强制 4~11s 的固定裁剪窗口**：极短碎片（`< 2.2s`）按整句向外微扩 1 句，超长选段（`> 16s`）按整句从尾部收缩，同时同步更新切片展示文本与音频范围，让切片时长自然适配表达内容（如 3s 干脆金句或 13s 完整案例）。
3. **邻句防串音吸附与纯 Python `wave` 裁剪**：
   - `snap_clip_bounds()` 结合邻句边界（`prev_end_ms / next_start_ms`）在 `±450ms` 内向真实停顿谷底轻柔吸附（留 `120ms` 句前缓冲与 `160ms` 句尾余音），绝不切进相邻句；最后调用纯 Python `wave` 的 `slice_audio_clip()` 做帧精确裁剪并施加 `15ms` 淡入淡出，直接输出跨浏览器原生可播 `.wav` 切片。
4. **历史记录短标题提炼与回填（`summary_title`）**：
   - 在 `PRACTICE_SYSTEM_PROMPT` JSON Schema 中零额外延迟同步产出 `ai_feedback.summary_title`（基于用户实际转录文本提炼 `≤ 10` 字中文主题短语或 `≤ 3` 词英文短语，剔除模式名与标点），由 `_normalize_summary_title()` 统一清洗与限长；
   - 对旧版本缺失 `summary_title` 的历史会话，`build_weekly_report()` 通过 `_ensure_session_summary_titles()` 触发一次性批量 AI 补全并经 `db.update_session_summary_title()` 写回 SQLite 永久缓存（离线/异常时自动降级 `_fallback_summary_title()`）。

---

## 6. 数据模型与存储生命周期

阶段一使用本地 SQLite（`prototype-py/data/italk.db`），表结构与阶段二 EdgeOne Makers PostgreSQL（Beta，待实施）保持 1:1 字段语义对齐；**以下 6 张业务表在用户系统 v1/v1.1 中结构未改**，新增的 12 张用户/配额表（含 v1.1 `login_guards`）只在 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) 第 10 节维护（SSOT，不在此重复 DDL）。此外还有两张可观测/恢复表：`analysis_logs`（`003_analysis_logs.sql`，阶段耗时与诊断）与 `analysis_results`（`005_analysis_results.sql`，按 `attempt_id + kind` 保存最终评分 JSON，用于断连恢复与幂等重放），两者均只在用户系统 SSOT 与迁移脚本中维护完整 DDL。

```sql
-- 1. 用户档案与游戏化进度
create table profiles (
  id text primary key,
  nickname text default '即席练习者',
  current_streak int default 0,
  longest_streak int default 0,
  streak_freeze_left int default 1,       -- 免断签盾牌（开局赠送1个，最多持有2个）
  xp_agility int default 0,               -- 临场敏捷度
  xp_structure int default 0,             -- 逻辑结构力
  xp_composure int default 0,             -- 控场稳健度
  last_practice_date text,
  daily_quota_used int default 0,
  quota_reset_date text,
  amethysts int default 5,                -- 紫水晶余额（开局赠送5枚，即席能力值每次整数上升+5枚）
  energy int default 5,                   -- 当前能量值（上限5/5，每天24:00自动充满）
  energy_reset_date text,                 -- 能量值最近重置日期（YYYY-MM-DD）
  ability_reward_level int default 1,     -- 已结算紫水晶奖励的即席能力值整数阶位
  streak_protected_date text,             -- 最近一次免断签盾牌自动保护日期（防同日重复扣减）
  practice_language text default 'zh',    -- 练习语言偏好：'zh' | 'random' | 'en'
  best_twister_3rep_s real,               -- 绕口令 3 遍 >=99% 准确率历史最快连读耗时（秒）
  created_at text default current_timestamp
);

-- 2. 每日训练记录
create table practice_sessions (
  id text primary key,
  user_id text not null,
  session_date text not null,
  warmup_type text,                       -- M01 / M24 / M02
  warmup_metrics text,                    -- JSON
  practice_type text not null,            -- M06 / M07 / M09 / M10 / M19
  prompt_payload text not null,           -- JSON
  transcript_segments text not null,      -- JSON（保留填充词与时间戳）
  acoustic_summary text not null,         -- JSON（语速、停顿比、F0、RMS）
  ai_feedback text not null,              -- JSON（4维评分、红牌、改写示范、OMNI评语）
  highlight_clip_url text,                -- 高光切片路径
  improve_clip_url text,                  -- 待优化切片路径
  reflection_good text,                   -- 微自省：今天做得最好的1点
  reflection_next_focus text,             -- 微自省：明天想改进的1个词/维度
  created_at text default current_timestamp
);

-- 3. 周度 5 分钟成长对比报告
create table weekly_reports (
  id text primary key,
  user_id text not null,
  week_start text not null,
  summary_metrics text not null,          -- JSON
  highlight_compare text not null,        -- JSON
  ai_weekly_advice text not null,
  created_at text default current_timestamp,
  unique (user_id, week_start)
);

-- 4. 每日 3 分钟组合换一换覆盖（每天限 1 次）
create table daily_combo_overrides (
  user_id text not null,
  combo_date text not null,
  warmup_code text not null,
  practice_code text not null,
  reroll_count int default 1,
  combo_json text not null,
  created_at text default current_timestamp,
  primary key (user_id, combo_date)
);

-- 5. MVP 里程碑成就解锁记录
create table user_achievements (
  user_id text not null,
  achievement_key text not null,
  unlocked_at text default current_timestamp,
  primary key (user_id, achievement_key)
);

-- 6. 分析耗时遥测记录（用于等待倒计时自校准）
create table analysis_timings (
  id text primary key,
  task_type text not null,                 -- warmup | practice
  asr_engine text not null,                -- qwen3.8-omni-flash | stepaudio-2.5-asr
  audio_duration_s real not null,
  total_ms int not null,
  created_at text default current_timestamp
);
```

**用户系统新增表（完整 DDL / 字段取值 / 事务边界见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) 第 10 节）**：

- 账号与访问：`accounts`（`role`/`status`/`gesture_hash`/`gesture_salt`/`signup_device_hash`/`signup_ip_hash`/`flags`）、`trial_seats`（预置 1..20 席）、`trial_config`（单行 `signup_open`/`invite_code_hash`/`invite_expires_at`）、`email_otps`（HMAC 摘要）、`auth_sessions`（token SHA-256）、`rate_limits`（固定窗口桶）、`guest_trials`、`audit_events`。
- 并发与预算：`practice_attempts`（warmup/practice claim/done 时间戳）、`llm_slots`（默认 2 槽）、`llm_usage_daily`（Asia/Shanghai 日汇总：`analyses_started`/`analyses_completed`/`model_calls`/tokens）。
- 关系：`accounts.id` 即业务 `user_id`，`profiles.id = accounts.id`；`practice_sessions.user_id` / `weekly_reports.user_id` / `user_achievements.user_id` 等沿用该 id。ADMIN_JZ 账号不占席（无 `trial_seats.account_id`），本地 ADMIN_JZ 不带 `signup_device_hash`；旧 `ADMIN` 在启动时迁移为 `ADMIN_JZ`。原有本地用户 `local-mvp-user` 与测试沙盒 `test-sandbox-user` 保留用于测试台/历史数据。
- 原子性：注册抢席、`practice/start` 扣能量建 attempt、claim step、获取并发槽、消费日预算、审批/停用/启用、OTP 验证均在事务/条件更新内完成；SQLite 用 `BEGIN IMMEDIATE`，迁移 PG 时改为事务 + 行锁/唯一约束/原子条件更新（待实施）。`accounts.email_canonical`、`username` 唯一；`idx_accounts_device_active` 为部分唯一索引（同设备仅 1 个非停用账号）。
- `save_reflection` 增加 `user_id` 归属过滤；`/api/clips/{filename}` 鉴权校验切片 URL 是否属于当前账号的 `practice_sessions`，旧 `/clips/*` 静态挂载已删除。

- **即席能力值、紫水晶、能量值与免断签盾牌经济系统（`db.py` + `main.py`）**：
  - **兼容迁移**：`init_db()` 对既有 SQLite `profiles` 自动执行幂等 `ALTER TABLE` 增量迁移，补齐 `amethysts`、`energy`、`energy_reset_date`、`ability_reward_level`、`streak_protected_date`、`practice_language`、`best_twister_3rep_s` 字段。
  - 完整经济模型与数值平衡见 [iTALK_Economy_Items_Energy_Design.md](./iTALK_Economy_Items_Energy_Design.md)；评分、三维 XP 与即席能力值公式见 [iTALK_Scoring_XP_Level_Design.md](./iTALK_Scoring_XP_Level_Design.md)。
- **练习语言偏好与双语题库（`POST /api/profile/settings` + `curriculum.py`）**：
  - 支持 `zh`（中文）/ `random`（随机）/ `en`（英文）持久化设置，切换后立即重算当日组合且不消耗「换一换」次数；`WARMUP_M02_TWISTERS` 已扩充至 10 中 + 10 英共 20 条绕口令，其余 7 类热身与实战均配齐双语题库。
- **热身即时 XP 与 28 项成就树判定**：`evaluate_warmup()` 完成后立即调用 `award_warmup_xp()` 发放阶段 XP，其中 `M02` 绕口令以 VAD 有效发声首尾跨度 `speech_span_s` 计量 3 遍连读耗时，在达成 `>= 3` 遍且准确率 `>= 99%` 时即时记录 `best_twister_3rep_s` 并触发绕口令能手/高手/大师（`10s / 7s / 5s`）成就解锁；`POST /api/sessions/{session_id}/reflect` 触发 `evaluate_and_unlock_achievements()` 对 5 大分支共 28 项成就做全量历史聚合并去重落库，同时向前端返回 `icon_url`、`badge_tag` 与实时进度（详见 [iTALK_Achievement_System_Design.md](./iTALK_Achievement_System_Design.md)）。
- **自适应等待倒计时预估模型（Bayesian-Damped EWMA）**：
  - 按 `(task_type, asr_engine)` 维护线性先验 `T_prior(audio_s) = base_s + per_audio_s * audio_s`（区分 `qwen3.8-omni-flash` 与 `stepaudio-2.5-asr`）。
  - 每次分析写入 `analysis_timings`（各组保留最新 30 条）；`get_latency_model()` 对最近 20 条实测/先验倍率 `actual_s / prior_pred_s` 按指数衰减权重 `0.8^age` 与先验伪样本（权重 `k=2.0` 锚定 `1.0`）计算阻尼校准倍率 `scale_factor`，再乘以 `1.08` 安全缓冲系数后随 `/api/bootstrap` 与每次 `/analyze` 下发前端，实现越用越准且偏向略早完成（不死卡 `0s`）的倒计时体验。
- **每日换一换接口**：`POST /api/daily-combo/reroll` 校验当日 `reroll_count < 1`，随机抽取不同于当前科目的 30s 热身与 90s 实战组合并持久化（超限返回 `409`）；`GET /api/bootstrap` 同步返回当日覆盖组合与 `reroll_remaining`。
- **本地沙盒免登录（`ITALK_LOCAL_AUTO_LOGIN=1`，2027-01-01 新增，仅本地 SQLite）**：`main.py` 的 `_request_account()` 解析顺序为「沙盒头 → 会话 Cookie → 本地免登录（`test_support.is_local_auto_login_enabled()` 返回 `test-sandbox-user` 投影，不写 `accounts`、不占席位、不签发会话 Cookie）」；`/api/auth/session` 新增 `is_sandbox / local_auto_login / local_auto_login_suppressed`，`/api/bootstrap.test_mode` 新增 `local_auto_login`。显式 `POST /api/auth/logout` 写入浏览器会话级 `italk_sandbox_optout` Cookie，之后回 landing（`local_auto_login_suppressed:true`）并可由 landing「进入本地沙盒」按钮调用 `POST /api/auth/local-auto-login` 清除标记重入。**四层护栏**：`ITALK_ENV=production`、`ITALK_ALLOW_TEST_MODE=0`、PG 后端（`ITALK_DB_BACKEND=pg` / EdgeOne PG 环境）任一命中强制无效；默认 `0`，`.env.example` 已列。前端 `auth.js` 的 landing 条件渲染「进入本地沙盒」并保留原登录/注册/游客入口；`app.js`「我的 → 账号」显示「本地沙盒 / test-sandbox-user」；`test-mode.js` 在免登录沙盒下锁定「测试沙盒」目标（「正式账号」目标置灰，因无正式会话）。
- **本地沙盒管理员（`ITALK_LOCAL_SANDBOX_ADMIN=1`，2027-01-01 新增，仅本地 SQLite）**：`main.py` 的 `_sandbox_public_account()` 在开关开启时把虚拟沙盒投影为 `role=admin`（`flags.local_sandbox_admin=true`），`_require_admin` 据此放行全部 `/api/admin/*`；`/api/auth/session` 与 `POST /api/auth/local-auto-login` 返回 `is_admin:true`；`/api/bootstrap.test_mode` 新增 `local_sandbox_admin`。虚拟账号不写 `accounts`、不占席位，管理台账号列表不包含沙盒；`ADMIN_JZ` 二步登录链路不变。护栏同免登录：`ITALK_ENV=production` / `ITALK_ALLOW_TEST_MODE=0` / PG 后端任一命中强制退回 `role=user`；默认 `0`。
- **测试模式与沙盒数据隔离（`test_support.py`，随 v1 用户系统调整）**：
  - **总开关与生产护栏**：`ITALK_ALLOW_TEST_MODE` 代码默认 `0`（本地 `.env.example` 置 `1`）；`ITALK_ENV=production` 时强制关闭 `/test` 与所有 `/api/test/*`（403），沙盒头部与 dev OTP 回显也同时失效。
  - **测试台界面现在必须先登录**：前端 `app.js` 启动先过 landing/登录门（`/api/auth/session`），未登录不会进入应用/测试台；登录后测试台用请求头 `X-iTALK-User-Id: test-sandbox-user` 映射沙盒账号（仅测试模式开启且非 production 时生效；其他取值或关闭时忽略）。**接口层**的沙盒头映射本身不依赖会话（无 Cookie 但带该头也会映射为沙盒），仅供本地开发/自动化；`/api/test/catalog`、`POST /api/test/build-combo`、`POST /api/test/mock-preview` 需要活动账号或沙盒头；`POST /api/test/synthesize-speech`、`POST /api/test/reset`、`POST /api/test/seed`、`POST /api/test/profile-tune` 只校验测试模式开关。真实 analyze 入口对沙盒**免 attempt_id**，但仍占用并发槽、每日预算与 `analysis-day:test-sandbox-user` 桶；测试台启用时前端自动带 `X-iTALK-Test-Bypass: 1`，仅测试模式开启时同样免 attempt（兼容「正式账号 production」目标与直达实战直注音频；生产无效）。
  - 测试模式默认指向 `test-sandbox-user`，使测试操作走**完全一致的生产接口与持久化逻辑**，同时与 `local-mvp-user` 及真实账号的记录、连胜、成就与切片文件隔离。
  - 测试台专用接口：`GET /test`（测试模式开启时 307 跳转 `/?test=1`）、`GET /api/test/catalog`（返回 `curriculum.py` 未抽样完整题库与随机词池）、`POST /api/test/build-combo`（按指定模式/随机项/自定义参数构建标准用户负载并可选写入当日组合且不消耗换一换次数）、`POST /api/test/synthesize-speech`（安全通过 UTF-8 临时文件调用 Windows SAPI 或节奏波形兜底合成 16kHz Mono WAV，支持句间精确静音插顿）、`POST /api/test/seed`（注入 `fresh` / `completed_today` / `streak_2_ready` / `streak_6_ready` / `weekly_rich` 沙盒场景）、`POST /api/test/profile-tune`（沙盒经济原子调参：支持 `energy`、`amethysts_delta`、`streak_freeze_left`、`xp_delta` 触发整数进阶发水晶）、`POST /api/test/reset`（重置换一换次数或清空数据，清空正式账号强制 `confirm_production=true` 保护）及 `POST /api/test/mock-preview`（零 API 成本 UI 状态预览）。
- **音频生命周期**：90 秒原始上传录音分析完成后立即删除临时文件，仅持久化保存 2 段自适应时长切片（`.wav`）。切片 URL 改为 `/api/clips/{filename}`（`evaluator.py` 与 `test_support.ensure_demo_clip` 同步），仅活动登录账号且为切片所属 `practice_sessions` 所有者时可下载；不再有公开 `/clips/*` 静态目录。旧客户端若仍存 `/clips/...` URL 将 404（本地测试数据可重新生成）。
- **OMNI 转写可靠性四层兜底（`audio_dsp.py` + `ai_clients.py` + `evaluator.py`）**：
  1. **Prompt 减负与预算扩容**：`qwen3.8-omni-flash` 兜底转写不再要求模型心算逐句时间戳（交由本地 VAD 停顿谷底精准吸附），并将 `max_tokens` 提升至 `4096`，同时记录 `finish_reason` 与 `usage`（实测 86s 音频仅纯转写即消耗 ~1257 `reasoning_tokens`）；
  2. **多信号完整性校验门（`check_asr_completeness`）**：基于 `effective_speech_ms`（纯有效发声时长）校验 `output_truncated`（`finish_reason == "length"`）、`empty_transcript`、中文有效语速 `< 105 字/分`、英文 `< 65 WPM` 及 `>= 25s` 单句塌缩；
  3. **VAD 停顿分段并发重试（`split_wav_on_pauses` + `transcribe_wav_chunked_omni`）**：触发校验门后按真实停顿谷底切为 `20~34s` 分段并发纯转写（`max_concurrency=3`），按块偏移独立执行音文对齐，严格择优（保留字数更多结果）；若重试后仍异常，置 `asr_quality_warning: true` 并在反馈页展示温和提醒卡片；
  4. **切片硬护栏（`_guard_degraded_slice_bounds`）**：防止单句塌缩或异常超长段（`> 35s`）导致高光/优化切片双双导出完整 86s 音频。

---

## 7. AI 评估 Prompt 设计与推理模型护栏

### 7.1 针对推理模型的工程护栏（实测总结）

基于当前 `deepseek-v4.1-flash` 与 `qwen3.8-omni-flash` 的实测特性，后端 `ai_clients.py` 强制实施以下护栏：
1. **充足 Token 预算**：两款模型均会先生成 `reasoning_content` 再输出最终 `content`，所有 JSON 评估调用统一设置 `max_tokens = 2048`（破冰轻量评估 `max_tokens = 1024`），防止思维链耗尽额度导致 `content` 为空。
2. **多模态音频编码规范**：调用 `qwen3.8-omni-flash` 时，强制先转码为 16kHz Mono WAV，再以 `{"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64,...", "format": "wav"}}` 提交。
3. **严格 JSON 解析与安全回退**：开启 `response_format: {"type": "json_object"}`，并对 Markdown 代码块包裹进行自动清洗提取；极端网络超时或模型异常时降级至规则+DSP 基础评估报告，确保 3 分钟体验永不白屏崩溃。

### 7.2 强制输出 Schema 与产品红线

System Prompt 硬性约束：**绝不做“背稿打分”，奖励结构清晰度、临场自然度与有效停顿；严禁复写原文时间戳，仅引用 `sentence_id`**。输出字段与 4 维仪表盘一一映射：

```json
{
  "scores": {
    "fluency": 78,
    "structure": 74,
    "presence": 85,
    "vocal_energy": 80
  },
  "overall_summary": "一句正向且具体的总结反馈",
  "pre_apology_alert": {
    "triggered": false,
    "sentence_id": null,
    "phrase": "",
    "feedback": ""
  },
  "structure_check": {
    "bluf_first_10s": true,
    "covered_parts": ["What", "So what"],
    "missing_parts": ["Now what"],
    "comment": "前10秒切题干脆，收尾若能明确一个行动请求会更有力。"
  },
  "special_mode_check": {
    "passed": true,
    "note": "第40秒突发词在6秒内通过类比自然融入。"
  },
  "clips": {
    "highlight": {
      "sentence_ids": [2, 3],
      "reason": "用具体场景举例，节奏稳健且没有多余填充词。"
    },
    "improve": {
      "sentence_ids": [5],
      "issue": "结尾连续出现两个“然后”，收束偏散。",
      "rewrite_demo": "因此我建议本周三前先把核心接口对齐，确保周五如期上线。"
    }
  }
}
```

---

## 8. 成本测算、安全防刷与 4 周落地排期

### 8.1 模型调用规划与单次闭环成本估算

| 阶段/链路 | 当前阶段一实际调用 | 接入 StepFun ASR 后（线上推荐） | 成本特征 |
| :--- | :--- | :--- | :--- |
| **30s 破冰（M01/M02/M24）** | M24 纯 VAD 优先；M01/M02 调 `qwen3.8-omni-flash` 音频转写 + 规则判定 | `stepaudio-2.5-asr` 转写 + 规则判定（M24 可 0 成本） | 低单价 Flash 模型 / 短音频 |
| **90s 实战语音转写 + 声音活力** | `qwen3.8-omni-flash`（一次多模态调用完成保真转写 + 原生语气评估） | `stepaudio-2.5-asr`（专职转写）+ 按关卡抽调 `qwen3.8-omni-flash` | 兼顾精度与原生听觉诊断 |
| **90s 实战结构化评分 + 改写** | `deepseek-v4.1-flash`（JSON 模式） | `deepseek-v4.1-flash` | Flash 级极低 Token 成本 |
| **周度成长报告** | `deepseek-v4.1-flash`（按需懒生成并缓存） | `deepseek-v4.1-flash` | 每周每用户最多 1 次；**当前未纳入并发槽/日预算（待补齐）**，仅 `refresh=true` 每用户 10 分钟限流 |
| **游客试玩（30s 热身 + 90s 实战）** | **0 次 LLM 调用**（仅浏览器本地录音 + 内存回放，不上传） | 同左（0 成本） | 不占席、不写练习数据；仅设备/IP 反滥用计数 |

> **v1 成本护栏（2026-12-27 已落地，详见 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md) 第 9 节）**：`POST /api/practice/start` 原子扣 5 能量并签发 attempt（默认 15 分钟、全局活跃上限 8）；analyze 进入模型前过 attempt claim（warmup/practice 各一次）、全局并发槽（默认 2、最多等 20s → 429 + `Retry-After: 10`）、每用户日上限（默认 8 → 429）、每日分析预算（默认 60/Asia-Shanghai → 503）；整请求 100 秒超时（504 并释放 claim/槽位）。空槽/预算/指标口径与紧急止血见 SSOT 第 9、13 节。**周报 LLM 调用尚未纳入 slot/预算**，为已知缺口。

### 8.2 安全与稳定性保障

1. **音频合法性校验**：后端统一校验文件大小（`512B ~ 6MB`，对齐 EdgeOne Makers Cloud Functions 请求体上限）与标准 RIFF/WAVE 头；前端过滤过短无效录音，避免无效消耗模型额度。
2. **密钥零泄露**：模型密钥仅通过 `model_selection.py` 从 `.env` 读取，绝不暴露至前端代码、日志或版本库；用户系统密钥仅通过环境变量读取（`ITALK_SECRET_KEY`、`ITALK_GESTURE_PEPPER`、`ITALK_IP_HASH_SECRET`、SMTP 密码等），文档只允许写变量名。会话 token 仅存 SHA-256、OTP/邀请码仅存 HMAC 摘要、设备/IP 仅存 HMAC、手势仅存 PBKDF2-HMAC-SHA256(200k + per-account salt + pepper)，**原文手势/验证码/邀请码/token 不落库、不写日志**。
3. **认证与跨站防护（v1/v1.1）**：无文字密码；landing + HttpOnly `SameSite=Lax` Cookie；`ITALK_ENV=production` 强制 `Secure`；非 GET 的 `/api/*` 携带 `Origin` 时校验 Host/`ITALK_PUBLIC_ORIGIN`（否则 `403 BAD_ORIGIN`）；移除 CORS 通配；关闭 `/docs`、`/redoc`、`/openapi.json`；统一加 `X-Content-Type-Options` / `Referrer-Policy` / `X-Frame-Options`。**管理员二步**：`ADMIN_JZ` 固定 Z 手势后还需 `ADMIN_TOKEN`（env `ADMIN_TOKEN`，兼容 `ITALK_ADMIN_TOKEN`）；第一步返回 HMAC 签名 + 5 分钟 TTL 的 `admin_challenge` 且不建会话；`POST /api/auth/admin/verify-token` 成功后才会话；token 只从环境变量读取、常量时间比较、不落库/不返回/不记录；管理员禁用邮箱 OTP 重置；旧 `first-gesture` 路由已删除、`admin_setup_available` 恒 false。切片由 `GET /api/clips/{file}` 校验归属后下发；`save_reflection` 以 `user_id` 过滤归属。
4. **限流与防刷（v1.1）**：**登录守卫 `login_guards` 每账号或未知标识 2 次失败/60 秒锁定**（`LOGIN_LOCKED` + `Retry-After`；管理员手势与 `ADMIN_TOKEN` 共用 `acct:<id>`；成功登录/OTP 重置/二步成功清守卫；旧 5 次/15 分钟与 `GESTURE_LOCKED` 废止）、登录 IP 30 次/15 分钟；注册/找回 OTP 邮箱 5 次/小时、IP 10 次/小时、60 秒冷却、单码 5 次尝试；游客同 IP 每日默认 5 次；每用户日分析默认 8 次；周报刷新每用户 10 分钟 1 次；同设备 Cookie 仅 1 个非停用账号；同 IP 24h 第 2 个注册 → `pending_review`（不硬封）；同 IP 24h 第 2 个注册与设备复用写入 flags/审计。`LOGIN_LOCKED` / `RATE_LIMITED` / `LLM_BUSY` 等带 `Retry-After`，`USER_DAILY_LIMIT` 不带；`ATTEMPT_BUSY` 为 409 且带 `Retry-After: 10`。
5. **测试模式与后门**：`ITALK_ALLOW_TEST_MODE` 默认 0；`ITALK_ENV=production` 强制关闭测试模式、本地 ADMIN_JZ seed/迁移、dev OTP 回显与沙盒头部；生产管理员 `ITALK_ADMIN_EMAIL` 开通路径待实施。本地 `.env` 的开发默认值（含本地 `ADMIN_TOKEN` 值，文档不记录）不得用于生产。
6. **已知缺口**：周报 LLM 未过并发槽/预算；生产管理员未实现；PG/EdgeOne 未部署；过期会话/OTP/attempt/审计/locked 守卫/管理 challenge 无后台清理（challenge 仅 5 分钟 TTL 校验、未一次性作废）；`EO-Connecting-IP` 在本地直连时可伪造、上线需由 EdgeOne 注入；详见 SSOT 第 15、17 节。
7. **客户端/链路断连的结果恢复（2026-12-27 已实现）**：后端 85s 成功落库证明函数未在 60s 被终止；60s 断连更可能来自 iOS Safari/WebKit 默认请求超时（约 60s）或链路，而非 EdgeOne `maxDuration`（原配置 120s 合法；仅根级 `overseasRegions` 无效，已改用 `cloudFunctions.regions.overseas`）。前端在请求已等待 ≥25s 后遇到 `Failed to fetch`/502/504（非后端明确超时）/`409 ANALYSIS_RUNNING` 时，不再立即判定结果丢失，而是每 1.5s 轮询 `GET /api/analysis/result`（最长约 55s，遇到 3 次连续网络错误或登录失效提前结束）。后端成功时保存完整响应 JSON，失败/超时时更新 `running → failed`；同一 `attempt_id + kind` 的重复 analyze 在 `done` 时直接返回已存结果（不重复调用模型），在有效 `running` 时返回 `409 ANALYSIS_RUNNING`。该能力依赖 `analysis_results` 表（本地 SQLite 幂等建表；EdgeOne PG 需执行 `005_analysis_results.sql`），未迁移时自动降级为原重试卡片，不阻断主分析链路。`analysis_results` 保存时顺带清理 48h 前旧记录，避免无限增长。

### 8.3 落地里程碑

| 阶段 | 核心交付物 | 关键验证指标 |
| :--- | :--- | :--- |
| **阶段一（当前）：本地全功能原型** | ① 基于实测模型更新技术架构；② Figma 移动端 UI 设计 + `design.md`；③ `prototype-py/` 全功能后端（DSP + `qwen3.8-omni-flash` + `deepseek-v4.1-flash` + SQLite）+ 移动端 Web 界面完整闭环；④ **用户系统 v1**（20 席邀请制、9 宫格手势、游客试玩、ADMIN 管理台、attempt/并发槽/日预算/100s 超时、`/api/clips` 鉴权）；⑤ **UX 迭代 v1.1**（极简 landing、手势即验 + 记住邮箱、2 次/60 秒 `LOGIN_LOCKED`、ADMIN_JZ 固定 Z + ADMIN_TOKEN 二步）；⑥ **2026-12-27 断连结果恢复 + 长音频 ASR 回退修复**；⑦ **2026-12-27 线上切片播放器修复（Node 路由 `.or()` → `.in()`、Blob 强一致、Range 206/416）** | 真实音频闭环端到端跑通；填充词检测、预先道歉红牌、静音谷底 2 段切片可播放、微自省与周报落库；**本轮（2026-12-27）：`pytest` 84 passed, 1 warning in 22.33s（无 skip/xfail；新增切片播放修复 4 项 + Node 契约脚本，另含结果恢复/幂等重放/PG 往返/StepFun 长音频分流与总预算/分片总预算/MP3 格式/强制二分/失败 net 诊断/edgeone.json 当前 schema）**；`scripts/test_clip_handler.mjs` 17 项通过；Headless Chrome 159 验证真实 MP3 切片 13.716s 可播放/seek（Range 206/200 双模式）；历史 UX v1.1 为 56 passed（QA 65.65s / 独立复跑 62.24s）及 Chrome 隔离副本浏览器实测（未入库、非仓库自动化）；本轮真实浏览器断网恢复/504 UI、Safari/WebKit 与 EdgeOne 线上复验待补；本地 `/admin` 与游客流程可用 |
| **阶段二：EdgeOne Makers + PostgreSQL + SES + COS/Blob 上线（待实施）** | 填入 `ASR_API_KEY` 启用 StepFun 专用 ASR；迁移前端至 EdgeOne Pages PWA；用户系统 12 表（含 `login_guards`）迁移 PostgreSQL（Beta）、验证码接 SES、切片接 COS/Blob、实现 `ITALK_ADMIN_EMAIL` 生产管理员开通、周报 LLM 纳入并发槽/预算 | iOS Safari / Android Chrome / 微信浏览器全兼容；端到端响应 `< 6s`；并发抢席/槽/预算在 PG 下压测通过；生产关闭测试后门与本地 ADMIN_JZ（`ADMIN_TOKEN` 换生产长随机值） |
| **阶段三：20 席种子用户灰度验证** | 通过公开邀请码邀请 20 名种子用户连续打卡 7 天（`/admin` 审批与停用回收） | 验证第 7 日留存率、切片回听完成率与开口自信度变化；观察模型预算/并发是否需调参 |

---

## 9. 用户系统与访问控制架构（v1，2026-12-27）

> 本节是架构视角的摘要；**规则、流程、错误码、完整表结构、API 契约、env 全表与验收清单以 [iTALK_User_System_Design.md](./iTALK_User_System_Design.md)（SSOT）为准**，此处不复制大表。

### 9.1 模块与职责

| 模块 | 职责 |
| :--- | :--- |
| `app/auth.py` | 账号（`accounts`）、邮箱规范化、9 宫格手势 PBKDF2、OTP（`email_otps`）、会话（`auth_sessions`）、20 席与邀请码（`trial_seats` / `trial_config`）、游客（`guest_trials`）、固定窗口频控（`rate_limits`）、**登录守卫（`login_guards`，2 次/60 秒 `LOGIN_LOCKED`）**、本地 `ADMIN_JZ` seed/旧 `ADMIN` 迁移 + 固定 Z 手势、**`ADMIN_TOKEN` 二步验证**（`admin_challenge` HMAC + 5 分钟 TTL + `verify_admin_token`）、`/api/admin/*` 业务函数、审计（`audit_events`） |
| `app/llm_guard.py` | `practice_attempts`（warmup/practice claim/done、TTL 15 分钟、全局活跃上限 8）、`llm_slots`（并发槽，默认 2，租约 120 秒）、`llm_usage_daily`（每日分析预算 60，Asia/Shanghai）、每用户日上限 8（`rate_limits` 的 `analysis-day:*` 桶）、准入/释放顺序 |
| `app/mailer.py` | 6 位验证码投递：本地 dev echo（仅 `ITALK_DEV_ECHO_OTP=1` 且 `ITALK_ALLOW_TEST_MODE=1` 且非 production）；SMTP（`ITALK_SMTP_*` + `ITALK_MAIL_FROM`）；未配置 → `503 MAIL_UNAVAILABLE`；腾讯云 SES 待接 |
| `app/errors.py` + `main.py` | `ApiError(detail, status_code, code, retry_after)` → `{"detail","code"}` + `Retry-After`；`_require_active_user_id`（业务接口）、`_require_admin`、`_require_test_mode`；CSRF Origin 中间件与安全响应头；`/api/auth/*`、`/api/trial/status`、`/api/guest/*`、`/api/clips/*`、`/api/admin/*` 路由 |
| `app/db.py` | 新表建表/索引（含 v1.1 `login_guards`，共 12 张用户系统表）、`BEGIN IMMEDIATE` 事务、`record_llm_usage`（token/调用记账）、`save_reflection(user_id=)` 归属过滤 |
| `app/static/auth.js` / `auth.css` / `admin.*` | **v1.1 极简 landing**（登录/注册/游客三按钮）、登录页（记住邮箱 + 手势画完即验 + 2 次/60 秒锁倒计时）、管理员 `ADMIN_TOKEN` 验证页、注册/找回/待审核、9 宫格手势盘（指针/触屏/键盘）、游客试玩、提交重试卡与账号区；独立 `/admin` 管理台（详见 [design.md](./design.md) 第 3 节） |

**当前运行形态**：单进程本地 FastAPI + SQLite；事务串行化依赖 SQLite `BEGIN IMMEDIATE`，并发槽依赖轮询 + 租约，超时依赖进程内 `asyncio.wait_for`。**以上均只在本地单机成立**，多实例/Serverless 需按第 4.2 节与 SSOT 第 15 节迁移（待实施）。

### 9.2 认证、会话、手势与 OTP（摘要）

- **注册**：邀请码 + 邮箱验证码 + 两次一致手势 → `POST /api/auth/signup/request-code` / `verify`；单事务校验邀请码、消费 OTP、复核邮箱/设备唯一、抢最低空席、判同 IP → `active` 或 `pending_review`、建 profile、写审计。
- **登录（v1.1）**：`POST /api/auth/login`，标识为规范化邮箱或用户名（本地管理员为 `ADMIN_JZ`），凭证为手势；无文字密码。**登录守卫 `login_guards`：每账号 `acct:<id>` 或未知标识 `ident:<HMAC(identifier)>` 2 次失败/60 秒锁定（`LOGIN_LOCKED` + `Retry-After`；锁定期正确手势/Token 也 429；成功登录、OTP 重置、二步成功清守卫）**；旧 5 次/15 分钟与 `GESTURE_LOCKED` 废止；登录 IP 桶 30 次/15 分钟保留；普通账号成功建会话并种 `italk_session`。
- **管理员二步（`ADMIN_JZ` + `ADMIN_TOKEN`）**：正确手势只返回 `{ok:true, requires_admin_token:true, admin_challenge, identifier:"ADMIN_JZ"}`、**不建会话/不设会话 Cookie**；`POST /api/auth/admin/verify-token {challenge, token}` 校验 HMAC 签名 + 5 分钟 TTL 的 challenge 与 `ADMIN_TOKEN`（`ADMIN_TOKEN`/`ITALK_ADMIN_TOKEN`，常量时间比较）→ 成功才建会话（`is_admin:true`）；错 token 第 1 次 `401 ADMIN_TOKEN_INVALID`、第 2 次 `429 LOGIN_LOCKED`（与手势共用守卫）；challenge 过期/篡改 `400 ADMIN_CHALLENGE_INVALID`；token 未配置 `503 ADMIN_TOKEN_UNCONFIGURED`。管理员禁止邮箱 OTP 重置手势；`first-gesture` 路由删除、`admin_setup_available` 恒 false；启动时旧 `ADMIN` 就地迁移为 `ADMIN_JZ` 并重写固定 Z 手势 `[1,2,3,5,7,8,9]`。
- **会话**：`auth_sessions` 只存 `SHA-256(token)`；HttpOnly + `SameSite=Lax` + Path=/；TTL 默认 30 天；`Secure` 由 `ITALK_COOKIE_SECURE`/`ITALK_PUBLIC_ORIGIN` 决定，**production 强制 Secure**；撤销：登出当前、重置手势全部、管理员 `revoke-sessions`、`disable`/`reject` 全部；禁用账号的会话查询即失效。
- **手势**：3×3 点 1..9，4–9 个不重复点；前端 Android 中点自动补入；注册/找回两次确认，登录一次且**画完即自动提交**；后端校验 + 12 个弱图案黑名单；PBKDF2-HMAC-SHA256 200,000 次，输入 `digits + 16-byte salt + ITALK_GESTURE_PEPPER`；绝不存原文/日志；管理员固定 Z 由 bootstrap 每次启动重写。
- **OTP 与邀请码**：均只存 HMAC 摘要（密钥 `ITALK_SECRET_KEY`）；OTP 6 位 / 10 分钟 / 一次性 / 5 次尝试 / 60 秒重发 / 邮箱 5 次·IP 10 次每小时；邀请码 `ITALK-` 前缀、明文仅在 rotate 响应返回一次、可设过期；普通用户重置手势撤销全部旧会话、清空 `acct:<id>` 守卫与旧 `gesture-fail` 桶；**管理员账号不发 reset 码、重置不生效**。
- **设备与 IP**：`italk_device` 180 天随机 token，服务端 HMAC 后入 `signup_device_hash`；部分唯一索引保证同设备仅 1 个非停用账号；IP 只存 HMAC（`ITALK_IP_HASH_SECRET`，客户端 IP 优先 `EO-Connecting-IP`）。同 IP 24h 第 2 个注册默认 `pending_review`（`ITALK_REVIEW_ON_SHARED_IP=1`），24h 惰性超时释放。
- **CSRF/安全头**：写请求 `Origin` 校验（Host/`ITALK_PUBLIC_ORIGIN`）；CORS 通配移除；FastAPI 文档关闭；`nosniff`、`Referrer-Policy: same-origin`、`X-Frame-Options: DENY`。
- **游客**：`/api/guest/status`、`/start`、`/complete`；设备哈希唯一 + 同 IP 每日 5 次；**零 LLM、零上传**；前端本地内存 Blob 回放，不写业务表、不占席；`complete` 接口存在但当前前端不调用。

### 9.3 attempt、并发槽、预算与 100s 超时（摘要）

```text
POST /api/practice/start
  └─ BEGIN IMMEDIATE：对齐每日状态 → 全局未过期 attempt 数 < 8 → 能量 ≥ 5 → 扣 5 → 插入 practice_attempts（TTL 900s）→ 返回 attempt_id
POST /api/warmup/analyze | /api/practice/analyze（multipart 带 attempt_id）
  └─ asyncio.wait_for(…, timeout=ITALK_ANALYSIS_TIMEOUT_S 默认 100s)
       1) claim step（warmup/practice 各一次；practice 需 warmup_done_at；条件 UPDATE）
       2) 全局并发槽 llm_slots（默认 2；最多等 20s；失败 429 LLM_BUSY + Retry-After:10；租约 120s）
       3) 每用户日上限（默认 8；429 USER_DAILY_LIMIT）
       4) 每日预算（默认 60；条件 UPDATE analyses_started < limit；失败 503 DAILY_BUDGET_EXHAUSTED）
       5) 评测（模型调用）→ 成功 mark done + analyses_completed+1；异常/取消释放 claim 与槽位
  超时 → 504 {"detail": "本次分析超时了…"}（无 code）；claim/槽位已释放，可同一 attempt 重试；能量与已受理计数不退
```

- **沙盒例外**：本地测试模式的 `test-sandbox-user` 分析免 attempt，但仍过并发槽、每日预算与 `analysis-day` 桶；生产强制关闭测试模式。游客完全不经过该链路。
- **周报**：`refresh=true` 每用户 10 分钟 1 次；周报 LLM 调用**未**接入并发槽/日预算（已知缺口，待补齐）。
- 阈值、桶名、错误码、紧急止血与已知边界见 SSOT 第 7、9、13、17 节。

### 9.4 `/api/clips` 鉴权

- 旧 `app.mount("/clips", StaticFiles(...))` 已移除；新路由 `GET /api/clips/{filename}` 依赖 `_require_active_user_id`；线上优先命中 EdgeOne Node 路由 `cloud-functions/api/clips/[filename].js`（语义与 FastAPI 回退一致）。
- 先校验 `filename` 不含路径（`Path(filename).name == filename`），再查 `practice_sessions` 是否存在 `user_id = 当前账号` 且 `highlight_clip_url`/`improve_clip_url` 等于 `/api/clips/<file>` 或旧 `/clips/<file>`；否则统一 404（不泄露存在性）。文件缺失 404。**Node 路由受 `@edgeone/makers-pg@0.0.2` 支持范围约束：归属校验只能用两次 `.in()` 并行查询（`highlight_clip_url` / `improve_clip_url`），禁止 `.or()`（2026-12-27 修复 0:00/0:00 播放失败的根因）；DB/Blob 异常分别返回 `503 CLIP_LOOKUP_FAILED` / `CLIP_STORAGE_UNAVAILABLE`。**
- 音频按扩展名返回 `audio/mpeg`（MP3）/`audio/wav`（WAV）；支持单段 `Range`（`bytes=a-b` / `bytes=a-` / `bytes=-n` → `206` + `Content-Range`；越界 → `416` + `bytes */total`；非法/多段 → 忽略并返回 `200` 全量），Node 路由另提供 `onRequestHead`；响应带 `Accept-Ranges: bytes`、`Cache-Control: private, no-store`。EdgeOne Blob 读取统一 `consistency:"strong"`（绕过 CDN 读缓存，刚切完的切片立即可播）；Python Blob 回退同样支持 Range 且经 `_internal/blob.js` 强一致读取。
- 新评估结果与测试演示切片统一返回 `/api/clips/<file>`；浏览器 `<audio>` 同源自动带 Cookie。测试沙盒通过沙盒头取自己的切片。旧前端缓存的 `/clips/...` URL 失效（本地可重跑生成）。

### 9.5 新增环境变量（摘要）

> 完整行为、默认值来源与生产建议见 SSOT 第 13 节；`.env.example` 已含本地开发模板。**生产必须替换密钥占位并设置 `ITALK_ENV=production`**。

| 变量 | 代码默认 | 用途 |
| :--- | :--- | :--- |
| `ITALK_ENV` | 空（模板 `local`） | `production` 强制关闭测试模式/本地 ADMIN_JZ seed/dev OTP/沙盒头并强制 Cookie Secure |
| `ITALK_SECRET_KEY` / `ITALK_GESTURE_PEPPER` / `ITALK_IP_HASH_SECRET` | 无（存在回退链） | 会话外 HMAC 主密钥（含登录守卫未知标识、管理员 challenge 签名）/ 手势 pepper / IP 哈希密钥；生产必须独立随机值 |
| `ITALK_PUBLIC_ORIGIN` / `ITALK_COOKIE_SECURE` | 空 / 未设置 | CSRF 白名单与 Cookie 安全策略（production 强制 Secure） |
| `ITALK_ALLOW_TEST_MODE` / `ITALK_DEV_ECHO_OTP` / `ITALK_LOCAL_ADMIN_BOOTSTRAP` | 0 / 0 / 0 | 本地测试模式、OTP 回显（需同时开测试模式）、本地 ADMIN_JZ 自动 seed/旧 `ADMIN` 迁移/固定 Z 重写；模板本地均 1 |
| `ADMIN_TOKEN`（兼容 `ITALK_ADMIN_TOKEN`） | 无 | 管理员二步验证 token（`.env.example` 占位 `change-me-…`；本地实际值只在本机 `.env`，文档不记录）；未配置时管理员登录返回 `503 ADMIN_TOKEN_UNCONFIGURED`；生产必须长随机值 |
| `ITALK_TEST_MODE` | 0 | 测试台前端默认入口（仅在测试模式允许时；`.env.example` 已列） |
| `ITALK_LOCAL_AUTO_LOGIN` | 0 | 本地沙盒免登录（**仅本地 SQLite**）：`1` 时自动以 `test-sandbox-user` 进入主界面；`ITALK_ENV=production` / `ITALK_ALLOW_TEST_MODE=0` / PG 后端任一命中强制无效；`.env.example` 已列 |
| `ITALK_LOCAL_SANDBOX_ADMIN` | 0 | 本地沙盒管理员（**仅本地 SQLite**）：`1` 时虚拟沙盒 `test-sandbox-user` 为 `role=admin`，可直接进 `/admin`；不写 `accounts`、不占席位；护栏同 `ITALK_LOCAL_AUTO_LOGIN`；`.env.example` 已列 |
| `ITALK_SESSION_TTL_DAYS` | 30 | 会话与 Cookie 有效期天数 |
| `ITALK_REVIEW_ON_SHARED_IP` | 1 | 同 IP 24h 第 2 个注册是否进 `pending_review` |
| `ITALK_GUEST_MAX_PER_IP_DAY` | 5 | 每 IP 每日游客启动上限 |
| `ITALK_LLM_CONCURRENCY` / `ITALK_LLM_WAIT_MAX_S` / `ITALK_LLM_SLOT_TTL_S` | 2 / 20 / 120 | 并发槽数 / 最长排队秒数 / 槽租约秒数 |
| `ITALK_LLM_THINKING_OFF` | `1` | 默认向 OMNI/TEXT 传递 `thinking: {"type": "disabled"}`（实测提速 47%~54% 且 `reasoning_tokens=0`，中英填充词零丢失）；设 `0` 可一键回滚 |
| `ITALK_OMNI_VOCAL_DIAG` | `0` | 启用 StepFun `stepaudio-2.5-asr` 时是否仍追加调用 `qwen3.8-omni-flash` 做原生听觉诊断（默认关闭，避免二次慢速音频上传） |
| `ITALK_STEPFUN_TOTAL_TIMEOUT_S` | `30`（秒） | StepFun 单次尝试总预算（connect+上传+推理）；超时即回退 OMNI/分片，避免阶段超时叠加 |
| `ITALK_OMNI_FULL_FALLBACK_MAX_S` | `34`（秒） | 实战音频超过该时长且 StepFun 失败时跳过整段 OMNI base64 上传，直接走停顿分片 OMNI |
| `ITALK_OMNI_CHUNK_TOTAL_TIMEOUT_S` | `30`（秒） | 单个 OMNI 分片调用总预算（connect+上传+推理）；超时该 chunk 返回 `error` 并写入分阶段诊断 |

> **StepFun `stepaudio-2.5-asr` 实测接口契约（已对齐官方文档）**：`POST /v1/audio/transcriptions`（`multipart/form-data`）仅支持 `response_format="json"` 或 `"text"`（不支持 `verbose_json`），返回 `{"text": "..."}`；若使用 Step Plan 套餐密钥，`ASR_BASE_URL` 需改为 `https://api.stepfun.com/step_plan/v1`。管理员可在 `/admin` 通过开关动态切换 `omni` / `stepfun`（持久化于 `trial_config.asr_engine`，增量迁移见 `migrations/004_asr_engine_setting.sql`）。

### 9.6 结构化日志与分阶段耗时（`obs_log.py` + `analysis_logs`）

- 每次 `/api/warmup/analyze`、`/api/practice/analyze` 分配 `trace_id`（通过 `X-Trace-Id` 响应头返回），stdout 输出单行 JSON（含 `stage`、`elapsed_ms`、`reasoning_tokens`、`finish_reason`、`error_type`；严禁记录密钥、原音或完整逐字稿）。
- 分阶段耗时（`dsp_ms` / `asr_ms` / `asr_retry_ms` / `text_ms` / `clip_ms` / `db_ms` / `total_ms`）与超时/异常写入 `analysis_logs`（SQLite 自动保留最新 200 条；EdgeOne PG 增量迁移见 `migrations/003_analysis_logs.sql`，已启用 RLS），管理员可通过 `GET /api/admin/logs` 及 `/admin` 查看。`error_msg` 存失败诊断 `diag_line`（上限 480 字符；`/admin` 显示前 240 并带完整 tooltip），含 StepFun/OMNI 失败的 `tcp/tls/up/ttfb/rd` 分阶段网络耗时（`_PhaseTimer.finalize_open()` 在超时/取消时补齐未完成 span）。
- `ai_clients`（按事件循环 `WeakKeyDictionary`）、`pg_client` 与 `storage` 均已启用 `httpx` 长连接池复用；`need_vocal_diag=False` 热身请求仅执行轻量纯逐字转写（`omni_warmup_asr`）。
| `ITALK_ANALYSIS_TIMEOUT_S` | 100（最小 5） | analyze 整请求超时（`asyncio.wait_for`；504 并释放 claim/槽位） |
| `ITALK_DAILY_ANALYSIS_BUDGET` / `ITALK_USER_DAILY_ANALYSES` | 60 / 8 | 全局每日分析预算 / 每用户每日分析上限（Asia/Shanghai） |
| `ITALK_MAX_ACTIVE_ATTEMPTS` / `ITALK_ATTEMPT_TTL_S` | 8 / 900 | 全局未过期 attempt 上限 / attempt 有效期（秒） |
| `ITALK_SMTP_HOST` / `ITALK_SMTP_PORT` / `ITALK_SMTP_USER` / `ITALK_SMTP_PASSWORD` / `ITALK_MAIL_FROM` | 空 / 465 / 空 / 空 / 空 | 真实 SMTP 发信（本地 dev echo 时不需要）；SES 待接 |

既有模型变量（`ASR_*`、`OMNI_*`、`TEXT_*`）与 `model_selection.py` 不变；`ITALK_TTS_*` 仍用于测试台语音合成。

### 9.6 当前实现 vs 待实施（明确）

| 能力 | 状态 |
| :--- | :--- |
| 账号/手势/OTP/会话/20 席/游客/ADMIN 管理台/attempt/并发槽/预算/100s 超时/`/api/clips` 鉴权/审计落库/固定窗口频控 + 约 60s 断连结果恢复/长音频 ASR 回退 + 切片播放器修复（Node 路由/Blob 强一致/Range） | **本地 SQLite 原型已实现**（2026-12-27 修复后 `pytest` 84 passed, 1 warning in 22.33s、无 skip/xfail；新增切片 Range/强一致/Node handler 契约 4 项 + `analysis_results` 恢复端点/幂等重放/ASR 分流与总预算/分片总预算/MP3 格式/强制二分回归；历史 56 passed 与浏览器证据见 [CHANGELOG.md](./CHANGELOG.md) 与 SSOT 第 16 节） |
| **UX 迭代 v1.1**：极简 landing、登录手势即验 + 记住邮箱、`login_guards` 2 次/60 秒 `LOGIN_LOCKED`、`ADMIN_JZ` 固定 Z + `ADMIN_TOKEN` 二步、旧首次设置流程删除 | **本地 SQLite 原型已实现**（`pytest` 56 passed：QA 65.65s / 独立复跑 62.24s；后端/接口层另有隔离库冒烟；**前端最终浏览器实测已完成**——真实 Chrome + 隔离副本/独立 DB，含两次真实 60 秒锁定与解锁、ADMIN_TOKEN 二步、landing/记住邮箱/游客/会话过期等；未入库；未验项见 CHANGELOG `[0.2.1]` Verified 与 SSOT 第 16 节） |
| EdgeOne Makers Cloud Functions（Python 3.10）+ PostgreSQL（Beta）+ SES + COS/Blob | **代码与 SQL 迁移就绪；2026-12-27 线上观测修复（edgeone.json Python 120s 嵌套、无 005 迁移则恢复降级）待重新部署/执行 005 后复验，不计为仓库自动化已验证** |
| `ITALK_ADMIN_EMAIL` 生产管理员邮箱验证码开通 | **待实施**（当前只有本地 ADMIN_JZ + `ADMIN_TOKEN` 后门；production 已强制关闭） |
| 周报 LLM 调用纳入并发槽/日预算 | **待补齐**（当前仅 `refresh` 每用户 10 分钟限流） |
| 过期会话/OTP/attempt/频控/审计与旧切片清理任务 | **待补齐** |
| 手机号验证、账号自助注销/改邮箱、审计查询 UI | **未实现**（预留后续） |
