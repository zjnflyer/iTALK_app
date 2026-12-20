# 即席（iTALK）MVP 技术架构文档

> **文档角色**：技术架构与模型接入单一事实源（SSOT） | **最后更新**：`2026-12-20` | **状态**：`Stage 1 已去 ffmpeg、完成音文自适应切片、双语题库设置、28项成就树与原创徽章、道具经济体系`  
> **关联文档**：[项目总览](./README.md) | [MVP 产品文档](./iTALK_MVP.md) | [训练方法数据库](./iTALK_Training_Methods_DB.md) | [成就树系统](./iTALK_Achievement_System_Design.md) | [评分与等级系统](./iTALK_Scoring_XP_Level_Design.md) | [道具与能量系统](./iTALK_Economy_Items_Energy_Design.md) | [界面设计规范](./design.md) | [模型配置](./model_selection.py) | [变更日志](./CHANGELOG.md)  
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
| **`[ASR]`** | **`stepaudio-2.5-asr`**（StepFun） | `POST https://api.stepfun.com/v1/audio/transcriptions`<br>（multipart 上传音频，非流式一次性返回完整结果） | ⏳ **未配置**<br>（`.env` 中 `ASR_API_KEY` 为空） | 作为首选专用语音转写通道预留；一旦填入 `ASR_API_KEY`，后端 `ASRAdapter` 自动切换至 StepFun 专用转写接口。 |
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

### 2.2 MVP 及未来演进技术栈总览

| 层级 | 阶段一：本地原型验证（当前） | 阶段二：Web 轻量化线上版 | 未来完整版演进（App 完整版） | 选型理由 |
| :--- | :--- | :--- | :--- | :--- |
| **前端应用** | **Mobile-First Web PWA**（单页移动端原型，由本地 FastAPI 静态托管，支持 390px 移动视口与桌面手机预览框） | **React / Next.js + TypeScript + Tailwind CSS (PWA)** | **Turborepo Monorepo**：Web 轻量化版 + **Expo (React Native)** iOS/Android 原生壳 | 第一阶段零构建依赖快速验证 3 分钟完整交互；样式令牌统一沉淀于 `design.md`，平滑迁移至 React/RN |
| **音频采集与 DSP** | 浏览器 `AudioWorklet`（`pcm-recorder-worklet.js`，含 `ScriptProcessor` 兜底）+ `OfflineAudioContext` 直录 **16kHz Mono WAV**；后端纯 Python `wave` + `numpy` 声学分析与帧精确 WAV 切片（**零 `ffmpeg` 依赖**） | 同左（完全复用，直接跑在 EdgeOne Makers Cloud Functions，无需额外系统二进制） | `expo-audio` / 原生 AudioEngine + 硬件回声消除（AEC） | 彻底消除浏览器容器差异（WebM/MP4）与云函数缺失 `ffmpeg` 的部署障碍，90s WAV 仅 `2.88MB`（远低于 `6MB` 上限） |
| **后端服务** | **本地 Python 3.11 + FastAPI + Uvicorn**（`prototype-py/`，通过 `uv` 管理环境） | **腾讯云 EdgeOne Pages (Makers)** Cloud Functions（或轻量容器 FastAPI） | 独立容器网关 / Serverless | 阶段一本地毫秒级调试 Prompt、DSP 与真实录音；API 契约完全 REST 化，零成本切换托管层 |
| **数据持久化** | **本地 SQLite（`prototype-py/data/italk.db`）** + 本地切片文件目录 | **Supabase**（PostgreSQL + Auth + RLS）+ EdgeOne Blob / COS | 同上 + CDN 加速 | 阶段一 SQLite 表结构严格对齐 Supabase Schema，支持打卡连胜、三维雷达、微自省与周报真落库 |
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
├── .env                          # 本地模型密钥配置（已 gitignore）
├── .env.example                  # 环境变量模板（[ASR] / [OMNI] / [TEXT]）
├── model_selection.py            # 统一模型配置加载器（唯一配置源）
├── iTALK_MVP.md                  # MVP 产品文档
├── iTALK_MVP_Tech_Architecture.md# 本文档（技术架构与实测 API 契约）
├── iTALK_Training_Methods_DB.md  # 32 项训练方法原子库
├── design.md                     # 移动端 UI/UX 设计系统规范（同步 Figma 设计稿）
├── prototype-py/                 # [阶段一] 本地全功能原型（FastAPI + DSP + Mobile Web UI）
│   ├── pyproject.toml            # Python 依赖定义（fastapi, uvicorn, httpx, numpy, python-multipart）
│   ├── app/
│   │   ├── main.py               # FastAPI 入口、路由挂载、静态前端与切片访问
│   │   ├── db.py                 # SQLite 持久化（profiles, practice_sessions, weekly_reports）
│   │   ├── curriculum.py         # 每日 3 分钟预设组合与 M01/M02/M24/M06/M07/M09/M10/M19 题库
│   │   ├── audio_dsp.py          # 纯 Python wave WAV 归一化、VAD 静音/停顿谷底检测、YIN 基频 F0、RMS 能量与帧精确 WAV 切片
│   │   ├── ai_clients.py         # 对接 model_selection.py：ASRAdapter / OMNI / TEXT 调用与兜底容错
│   │   ├── evaluator.py          # 规则初筛（填充词/预先道歉/绕口令分词）+ 声文融合评估与音文自适应对齐管线
│   │   ├── test_support.py       # 测试模式后端支持（WAV 语音合成、沙盒场景预设与零 API UI 预览）
│   │   └── static/               # 移动端 MVP Web 界面（用户版 UI + pcm-recorder-worklet + 外挂式 test-mode.js/css 测试台）
│   ├── tests/                    # 端到端与模块验证测试（音频合成、DSP、音文对齐、API、测试模式与完整闭环）
│   └── data/                     # 运行时 SQLite 数据库与自适应 .wav 音频切片（已忽略不提交）
├── apps/                         # [阶段二预留] Next.js PWA / Expo RN
└── supabase/                     # [阶段二预留] PostgreSQL Migrations
```

---

## 3. 系统总体架构与核心数据流

### 3.1 总体架构图

```mermaid
flowchart TD
    User["移动端 Web MVP (AudioWorklet 直录 16kHz WAV)"] -->|"1. 16kHz Mono WAV + 交互事件时间戳"| API["本地 FastAPI / 未来 EdgeOne Cloud Functions"]
    API -->|"2. 纯 Python wave 归一化 + VAD/F0/RMS 声学分析"| DSP["Python 声学 DSP 引擎 (Ground Truth)"]
    API -->|"3a. ASR_API_KEY 已配置"| ASR["StepFun stepaudio-2.5-asr (/audio/transcriptions)"]
    API -->|"3b. 原生音频直通 / 语气感染力诊断"| OMNI["qwen3.8-omni-flash (data:audio/wav;base64)"]
    DSP -->|"有效语音轴 + 停顿谷底对齐 (±450ms)"| Eval["规则初筛 + 声文融合评估器"]
    ASR --> Eval
    OMNI --> Eval
    Eval -->|"4. 结构/气场/4维评分 + 句号索引 + 改写示范"| TEXT["deepseek-v4.1-flash (JSON Mode)"]
    TEXT -->|"5. 完整语义句自适应裁剪 2 段 .wav 切片 (wave)"| Clip["本地切片目录 / 未来 COS & Blob"]
    Eval -->|"6. 写入练习记录 / 打卡连胜 / 能力雷达 / 周报"| DB["本地 SQLite / 未来 Supabase PostgreSQL"]
```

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

---

## 4. 双阶段开发与部署演进方案

### 4.1 阶段一（当前）：本地全功能原型开发与验证

在 `prototype-py/` 下使用 **Python 3.11 (`uv`) + FastAPI + SQLite + 移动端 Web UI** 完整跑通全部 MVP 业务闭环：
- **真模型接入**：直接复用根目录 `model_selection.py` 读取 `.env`，调用实测可用的 `qwen3.8-omni-flash`（多模态音频转写 + 语气诊断）与 `deepseek-v4.1-flash`（JSON 结构化评估），并在填入 `ASR_API_KEY` 后无缝启用 StepFun `stepaudio-2.5-asr`。
- **真声学 DSP 与纯 Python `wave` 切片**：彻底移除 `ffmpeg`，前端直录 16kHz 单声道 WAV，后端通过标准库 `wave` + `numpy` 完成 WAV 归一化、自适应噪声门限 VAD、细粒度停顿谷底（`>= 180ms`）、YIN 基频 `F0`、RMS 能量动态方差与自适应帧精确 `.wav` 切片裁剪（内置 `15ms` 淡入淡出防爆音）。
- **真全流程移动端 UI**：依据 `design.md` 与 Figma 设计稿实现完整移动端交互闭环：首页每日 3 分钟能量环 & 连胜 & 三维雷达 → 30 秒破冰（M01/M02/M24 三种均可练）→ 瞬时正反馈勋章 → 90 秒即兴实战（M06/M07/M09/M10/M19 五种模式全支持）→ 60 秒 AI 切片反馈（4 项指标 + 红牌检测 + 2 段原声切片播放器 + 改写示范）→ 20 秒微自省归档 → 周度 5 分钟成长对比卡。

### 4.2 阶段二（后续）：EdgeOne Makers（`italk.junnianzheng.cc`）全栈部署与约束适配

作为个人网站 `junnianzheng.cc` 的独立子应用项目部署于 **EdgeOne Makers**（自定义子域名 `italk.junnianzheng.cc`，与主站仓库及 `/api/*` 路由解耦）：

| EdgeOne Makers 能力项 | 免费版官方配额与限制 | 本项目架构适配策略 |
| :--- | :--- | :--- |
| **Cloud Functions** | 支持 Python 3.10 / Node 24；代码包 `≤ 128MB`；请求体 `≤ 6MB`；超时可配至 `120s` | ① 后端已彻底去 `ffmpeg`，仅依赖标准库 `wave` + `numpy`，轻松落在 `128MB` 包体配额内；<br>② 浏览器直录 16kHz Mono WAV（30s ≈ `960KB`、90s ≈ `2.88MB`），天然满足 `≤ 6MB` 请求体上限；<br>③ 路由函数配置合理超时以覆盖多模态评估链路 |
| **Edge Functions** | JS 运行时；代码包 `≤ 5MB`；CPU `≤ 200ms` | 可用于轻量鉴权、限流与同项目 Blob 预签名上传/读取桥接 |
| **自定义域名与地域** | 免费自动 SSL（浏览器麦克风强依赖 HTTPS） | 绑定子域名 `italk.junnianzheng.cc`；后端直连 `openclaw.sany.com.cn` / `api.stepfun.com` 均为国内可访问端点 |
| **PostgreSQL (Beta) & Blob** | PostgreSQL 托管关系表；Blob 默认可用（单对象 `≤ 25MB`、总量 `1GB`，当前仅提供 Node SDK `@edgeone/pages-blob`） | 结构化业务表直接接入 EdgeOne Makers PostgreSQL；自适应 `.wav` 切片（~`120~450KB`/段）可通过同项目轻量 Node Function 接入 `@edgeone/pages-blob` 存储或直返 |

---

## 5. 核心业务模块技术实现拆解

### 5.1 浏览器直录 16kHz PCM WAV 跨端兼容架构（去 `ffmpeg`）

1. **端侧 Web Audio 统一采集**：
   - 前端通过 `AudioWorkletNode`（`/static/pcm-recorder-worklet.js`，不可用时自动降级 `ScriptProcessorNode`）直接采集单声道 Float32 PCM 帧；M19 AI 插话期间暂停写入，天然避免 TTS 回声污染。
   - 停止录音时通过 `OfflineAudioContext`（含盒式低通抗混叠线性降采样兜底）重采样至 `16000 Hz`，前端 5ms 内封装为标准 44 字节头 `16kHz / 16-bit / Mono` RIFF PCM WAV（`audio/wav`）上传。
2. **后端零 `ffmpeg` 纯 Python `wave` 归一化**：
   - `audio_dsp.convert_to_wav16k()` 使用 Python 标准库 `wave` 校验 RIFF/WAVE 头；若已是 `16kHz / 16-bit / Mono` 则 0ms 零重采样直通；若接收到其他采样率/位深/立体声 WAV（如 48kHz 立体声），由纯 `wave` + `numpy` 自动降混并抗混叠重采样为 16kHz 单声道 WAV，直接满足 `qwen3.8-omni-flash` `data:audio/wav;base64,...` 规范。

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

阶段一使用本地 SQLite（`prototype-py/data/italk.db`），表结构与阶段二 Supabase PostgreSQL 保持 1:1 字段语义对齐：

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
- **测试模式与沙盒数据隔离（`test_support.py`）**：
  - 所有标准业务接口通过请求头 `X-iTALK-User-Id` 支持多账号隔离（受 `ITALK_ALLOW_TEST_MODE` 控制，本地原型默认开启，线上可通过 `ITALK_ALLOW_TEST_MODE=0` 关闭）。测试模式默认指向 `test-sandbox-user`，使测试操作走**完全一致的生产接口与持久化逻辑**，同时与正式账号 `local-mvp-user` 的记录、连胜、成就与切片文件完全隔离。
  - 新增测试台专用接口：`GET /test`（307 跳转 `/?test=1`）、`GET /api/test/catalog`（返回 `curriculum.py` 未抽样完整题库与随机词池）、`POST /api/test/build-combo`（按指定模式/随机项/自定义参数构建标准用户负载并可选写入当日组合且不消耗换一换次数）、`POST /api/test/synthesize-speech`（安全通过 UTF-8 临时文件调用 Windows SAPI 或节奏波形兜底合成 16kHz Mono WAV，支持句间精确静音插顿）、`POST /api/test/seed`（注入 `fresh` / `completed_today` / `streak_2_ready` / `streak_6_ready` / `weekly_rich` 沙盒场景）、`POST /api/test/profile-tune`（沙盒经济原子调参：支持 `energy`、`amethysts_delta`、`streak_freeze_left`、`xp_delta` 触发整数进阶发水晶）、`POST /api/test/reset`（重置换一换次数或清空数据，清空正式账号强制 `confirm_production=true` 保护）及 `POST /api/test/mock-preview`（零 API 成本 UI 状态预览）。
- **音频生命周期**：90 秒原始上传录音分析完成后立即删除临时文件，仅持久化保存 2 段自适应时长切片（`.wav`）。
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
| **周度成长报告** | `deepseek-v4.1-flash`（按需懒生成并缓存） | `deepseek-v4.1-flash` | 每周每用户最多 1 次 |

### 8.2 安全与稳定性保障

1. **音频合法性校验**：后端统一校验文件大小（`512B ~ 6MB`，对齐 EdgeOne Makers Cloud Functions 请求体上限）与标准 RIFF/WAVE 头；前端过滤过短无效录音，避免无效消耗模型额度。
2. **密钥零泄露**：所有模型密钥仅通过 `model_selection.py` 从 `.env` 读取，绝不暴露至前端代码、日志或版本库。
3. **每日限额与防刷**：线上版通过 EdgeOne 边缘频控 + `profiles.daily_quota_used` 限制单用户免费额度。

### 8.3 落地里程碑

| 阶段 | 核心交付物 | 关键验证指标 |
| :--- | :--- | :--- |
| **阶段一（当前）：本地全功能原型** | ① 基于实测模型更新技术架构；② Figma 移动端 UI 设计 + `design.md`；③ `prototype-py/` 全功能后端（DSP + `qwen3.8-omni-flash` + `deepseek-v4.1-flash` + SQLite）+ 移动端 Web 界面完整闭环 | 真实音频闭环端到端跑通；填充词检测、预先道歉红牌、静音谷底 2 段切片可播放、微自省与周报落库 |
| **阶段二：EdgeOne + Supabase 上线** | 填入 `ASR_API_KEY` 启用 StepFun 专用 ASR；迁移前端至 EdgeOne Pages PWA + Supabase Auth/Storage | iOS Safari / Android Chrome / 微信浏览器全兼容；端到端响应 `< 6s` |
| **阶段三：种子用户灰度验证** | 邀请 20~50 名种子用户连续打卡 7 天 | 验证第 7 日留存率、切片回听完成率与开口自信度变化 |
