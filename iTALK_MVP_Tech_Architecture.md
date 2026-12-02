# 即席（iTALK）MVP 技术架构文档

> **关联文档**：[MVP 产品文档](./iTALK_MVP.md) | [训练方法数据库](./iTALK_Training_Methods_DB.md)  
> **架构定位**：以**最低研发与运维成本**快速上线并验证“3 分钟每日闭环”留存假设，同时保证后端 API 彻底解耦，为后续平滑扩展至 **iOS / Android 完整版 App** 与 **多模态原生音频升级** 留出清晰接口。

---

## 1. 核心架构目标与技术约束

结合产品文档中的业务闭环，本架构必须同时满足以下 5 项硬约束：

1. **端到端低延迟**：30 秒破冰结束须在 **1~3 秒内** 触发瞬时正反馈；90 秒实战提交后须在 **3~6 秒内** 展示 4 项量化指标与 2 段切片。
2. **绝不丢失口语填充词**：ASR 必须关闭“口语顺滑 / 过滤语气词”，完整保留 `um / uh / 那个 / 然后 / 就是` 及其词级时间戳，否则流畅度评估失效。
3. **声文双维融合**：纯文本 LLM 无法感知“声音活力（语速与音调起伏度 Pitch Variation）”与“句尾呼吸停顿”，必须引入**端侧轻量声学 DSP** 补齐物理特征。
4. **精准切片不截字**：高光切片与优化切片（5~10 秒）必须基于词级时间戳 + 静音谷底吸附算法截取，避免截在半个字中间。
5. **极致成本控制**：单次完整 3 分钟闭环的 AI 推理成本控制在 **¥0.04 以内**，MVP 基础设施尽量依托 Serverless 免费配额实现“零固定服务器闲置成本”。

---

## 2. 总体技术栈选型与跨端演进路线

### 2.1 MVP 及未来演进技术栈总览

| 层级 | MVP 阶段选型（Web 轻量化版） | 未来完整版演进（App 完整版） | 选型理由 |
| :--- | :--- | :--- | :--- |
| **前端应用** | **Next.js / React + TypeScript + Tailwind CSS (Mobile-First PWA)** | **Turborepo Monorepo**：保留 Web 轻量化引流版 + 新增 **Expo (React Native)** iOS/Android 原生壳 | 共享 API SDK、状态管理与评分协议；Web 端免下载秒开试练，App 端独享端侧降噪/AEC 与本地提醒 |
| **音频采集与 DSP** | 浏览器 `MediaRecorder` + `Web Audio API (AudioWorklet)` | `expo-audio` / 原生 AudioEngine + 硬件回声消除（AEC） | 端侧 0 成本完成 VAD 静音检测、首字延迟与基频 `F0` 提取 |
| **托管与 Serverless** | **腾讯云 EdgeOne Pages (Makers)**（静态托管 + Cloud Functions） | 同上（或独立网关容器服务） | 自带全球加速、免费 HTTPS（麦克风强依赖）、Python/Node Cloud Functions、KV/Blob |
| **数据库与鉴权** | **Supabase**（PostgreSQL + Auth + RLS） | 同上 | 免费额度充足，内置微信/邮箱/匿名试用升级登录，EdgeOne 官方有成熟集成方案 |
| **音频切片存储** | **EdgeOne Blob / Supabase Storage / 腾讯云 COS** | 腾讯云 COS（CDN 加速回放） | 仅存 2 段 5~10s 切片（~50KB/次），90s 原音频分析后自动清理 |
| **ASR 语音识别** | **阿里云百炼 `Fun-ASR` / `qwen3-asr-flash`**（或火山引擎 `Doubao-ASR`） | 同上（高并发后可切私有化 `FunASR` / `SenseVoice`） | 中文及中英混杂口语精度高，支持词级时间戳与保留填充词，约 `¥0.00022/秒` |
| **文本评估 LLM** | **DeepSeek-V3.2**（主评估）+ **Qwen-Flash**（极速兜底/破冰） | 混合引入 **`qwen3.8-omni-flash`** / **`gemini-3.8-flash`** 做高阶语气魅力诊断 | 逻辑结构（WSN/BLUF）拆解锐利，成本极低（单次 ~¥0.005） |
| **TTS 语音提示** | 预生成静态音频文件（M10/M19 打断提示音）+ 轻量按需 TTS | 端侧/流式 TTS 实时语音合成 | MVP 阶段避免全双工 Realtime API 的高额账单与回声自激问题 |

### 2.2 仓库目录规划（Monorepo 预留架构）

为确保 Web MVP 代码可直接复用于未来的 iOS/Android App，推荐从 Day 1 采用 **Monorepo** 组织代码（MVP 阶段先启用 `apps/web` 与 `packages/core`，预留 `apps/mobile`）：

```text
iTALK_app/
├── apps/
│   ├── web/                      # [MVP] React/Next.js PWA（部署至 EdgeOne Pages）
│   │   ├── src/audio/            # Web Audio DSP（VAD + Pitch F0 + 格式兼容录音）
│   │   └── ...
│   └── mobile/                   # [V1.0 预留] Expo (React Native) iOS & Android 完整版
├── cloud-functions/              # EdgeOne Pages Cloud Functions（Python 3.10 / Node.js 20）
│   └── api/
│       ├── practice/             # 题目下发、实战分析提交、切片对齐
│       ├── warmup/               # 破冰快速评估
│       ├── reflect/              # 微自省归档 & 周复盘生成
│       └── health.py
├── edge-functions/               # EdgeOne 边缘节点轻量路由 / 鉴权 / 限流
├── packages/
│   └── core/                     # 跨端共享 TS 包：类型定义、训练题库 Schema、得分计算器、API SDK
├── prototype-py/                 # [Week 1] 本地 Python 验证脚本（FastAPI + librosa + Prompt 调优）
├── supabase/
│   └── migrations/               # PostgreSQL 表结构与 RLS 策略
└── edgeone.json                  # EdgeOne Pages 路由、函数超时与地域配置
```

---

## 3. 系统总体架构与核心数据流

### 3.1 总体架构图

```mermaid
flowchart TD
    User["用户端 (Mobile-First Web PWA / 未来 RN App)"] -->|"1. 采集 16kHz 音频 + 端侧 VAD/Pitch DSP"| AudioPkg["压缩音频 Opus/MP4 (< 1MB) + 声学特征 JSON"]
    User -->|"HTTPS / CDN 静态资源"| EOEdge["腾讯云 EdgeOne 边缘节点 (WAF + 速率限制 + 静态托管)"]
    EOEdge -->|"/api/* 动态请求"| EOCloud["EdgeOne Cloud Functions (Python 3.10 / Node 20, 超时 60s)"]

    EOCloud -->|"2. 带词时间戳 & 保留填充词识别"| ASR["阿里云百炼 Fun-ASR / qwen3-asr-flash"]
    EOCloud -->|"3. 规则初筛 (填充词/预先道歉) + 声文融合评估"| LLM["DeepSeek-V3.2 / Qwen-Flash"]
    EOCloud -->|"4. 读写训练记录 / 用户打卡 / 周报"| DB["Supabase (PostgreSQL + Auth)"]
    EOCloud <-->|"5. 暂存原音 & 持久化 5~10s 切片"| Storage["EdgeOne Blob / 腾讯云 COS"]
    EOEdge <-->|"会话状态 / 每日挑战缓存"| KV["EdgeOne Pages KV"]
```

### 3.2 “90 秒即兴实战 + 60 秒 AI 切片反馈”核心时序图

```mermaid
sequenceDiagram
    autonumber
    participant U as 客户端 (Web Audio DSP)
    participant F as EdgeOne Cloud Function
    participant A as ASR (Fun-ASR)
    participant L as LLM (DeepSeek-V3.2)
    participant S as 存储与数据库 (COS/Supabase)

    U->>U: 90秒录音 + 实时提取 VAD 静音段 & 基频 F0 曲线
    U->>U: 压缩为 Opus/AAC (< 800KB)，校验有效语音 ≥ 8s
    U->>F: POST /api/practice/analyze (音频 + 声学摘要 + 题型ID)
    F->>A: 提交音频（关闭口语顺滑，开启词级时间戳）
    A-->>F: 返回逐词时间戳序列（含 um/uh/那个 等填充词）
    F->>F: 代码计算净语速(字/分)、填充词数、按句切分并编号
    F->>F: 规则检测前15s“预先道歉”候选句
    F->>L: 发送 [编号句子 + 声学特征摘要 + 框架卡 Rubric]
    L-->>F: 返回 JSON（4维评分 + highlight_id + improve_id + 精简改写）
    F->>F: 查表还原时间戳 + 向最近 VAD 静音谷底吸附（±300ms）
    F->>S: 写入评估报告 & 裁剪保存 2 段 5~10s 切片（丢弃 90s 原音）
    F-->>U: 返回仪表盘数据 + 2 段切片 URL/时间戳 + 改写文本（总耗时 3~6s）
```

---

## 4. 双阶段开发与腾讯云 EdgeOne Pages 部署方案

### 4.1 阶段一（Week 1）：本地 Python 算法与 Prompt 验证

在接入任何前端和云平台前，先在本地 `prototype-py/` 下使用 **Python 3.10 + FastAPI** 跑通离线评估闭环：
- 使用 `librosa` / `parselmouth` 提取真实的 Pitch F0 与停顿分布作为**声学基准线（Ground Truth）**，用来校准后续浏览器 JS 端侧简化版算法的精度。
- 对比测试不同 ASR 参数是否完整保留了 `"嗯 / 那个 / 然后 / um"`，验证词级时间戳对切片裁剪的准确率。
- 迭代固化“绝不背稿打分”的评分 Prompt 与 JSON Schema。

### 4.2 阶段二（Week 2+）：EdgeOne Pages（Makers）全栈部署与约束规避

充分利用 EdgeOne Makers 的免费配额承接 MVP 上线，但需严格遵循平台边界：

| EdgeOne Makers 能力项 | 免费版官方配额与限制 | 本项目架构规避与适配策略 |
| :--- | :--- | :--- |
| **Cloud Functions** | 支持 Python 3.10 / Node 20；代码包 `≤ 128MB`；请求体 `≤ 6MB`；默认超时 30s（可配至 `120s`）；100 万次/月 | ① 禁止打入 `PyTorch/librosa` 等重型包，纯请求外部 ASR/LLM API；<br>② 前端音频必须压缩至 `< 1MB` 再上传；<br>③ 在 `edgeone.json` 将 `maxDuration` 设为 `60s` |
| **Edge Functions** | JS 运行时；代码包 `≤ 5MB`；请求体 `≤ 1MB`；CPU `≤ 200ms`；300 万次/月 | 仅用于 JWT 校验、每日题库下发（读 KV）、限流拦截，不处理音频文件 |
| **自定义域名与备案** | 免费绑定域名 + 自动免费 SSL（HTTPS） | **重要**：若域名**未完成工信部 ICP 备案**，加速区域必须选 **`全球可用区（不含中国大陆）`**（国内访问偏慢）；备案完成后立即切回 **`中国大陆可用区`** |
| **函数部署地域** | 免费版中国大陆区默认 `ap-guangzhou`，海外区默认 `ap-singapore`（不可改） | 部署在广州节点时，**后端只调用国内合规大模型（百炼/火山/DeepSeek）**，不直连海外 Gemini/OpenAI |
| **KV & Blob 存储** | KV `1GB`（单值 1MB）；Blob `1GB`（单值 25MB） | KV 缓存每日挑战题库与限流计数；Blob 仅存 5~10s 切片（可支撑约 15,000+ 条切片） |

#### `edgeone.json` 关键配置示例

```json
{
  "cloudFunctions": {
    "maxDuration": 60
  },
  "rewrites": [
    {
      "source": "/api/:path*",
      "destination": "/cloud-functions/api/:path*"
    }
  ]
}
```

> **备选逃生通道**：如果后期需要运行无法放入 128MB Cloud Function 的重型 Python 声学模型（如自建 `SenseVoice` 或 `parselmouth`），只需保留 EdgeOne Pages 托管静态前端，将 `/api/*` 反向代理至一台轻量应用服务器（FastAPI），前端与 Supabase 数据层零改动。

---

## 5. 核心业务模块技术实现拆解

### 5.1 浏览器录音跨端兼容性方案

Web MVP 最大的端侧坑点在于桌面 Chrome、Android 与 iOS Safari 对音频编码支持的碎片化：

1. **MIME Type 运行时探测优先级**：
   - 优先检测 `audio/webm;codecs=opus`（Chrome / Edge / Android，压缩率极高，90s 约 `350KB`）。
   - 降级检测 `audio/mp4;codecs=mp4a.40.2` 或 `audio/mp4`（iOS Safari / 微信内置浏览器原生支持，90s 约 `700KB`）。
   - 若均不支持，使用 `AudioWorklet` 采集 PCM 并在端侧编码为 16kHz 单声道压缩 WAV/MP3（16kHz 16bit mono 90s 约 `2.88MB`，仍在 Cloud Function 6MB 限制内）。
2. **权限与生命周期保护**：进入“每日 3 分钟”页面前先通过“试音/麦克风授权引导”激活 `AudioContext`（满足 iOS Safari 必须由用户点击手势解锁音频上下文的限制），并锁定屏幕唤醒（Screen Wake Lock API）防止 90 秒发言中途手机息屏中断录音。

### 5.2 端侧轻量声学 DSP 引擎（零后端算力成本）

在录音的同时，前端通过 `AudioWorklet` 以 `20ms` 为一帧滑动计算以下声学特征，随音频一同打包提交给后端：

- **VAD 静音段序列 `silence_segments`**：基于短时能量（RMS）+ 过零率动态噪声阈值（练前 1 秒采样环境底噪），记录所有 `≥ 300ms` 的静音起止 `[start_ms, end_ms]`。
  - 直接产出：**句间有效停顿比例**（`0.5s~1.5s` 的自然停顿占比）、**首字反应延迟（ms）**、**有效说话总时长**（`< 8s` 直接前端拦截提示重录）。
- **基频 `F0`（Pitch）统计特征**：使用简化版 **YIN 算法**在人声有效帧（`80Hz~400Hz`）上计算基频，仅上传聚合统计量：
  - `f0_median`（基频中位数）、`f0_iqr`（四分位距，衡量**音调起伏度**是否平直）、`f0_first_15s_vs_rest`（对比开场与后半段音高，辅助识别紧张导致的嗓音飙高）。
- **能量动态方差 `rms_std`**：衡量重音抑扬顿挫，与 `f0_iqr` 共同构成仪表盘第 4 项 **“声音活力”** 的客观依据。

### 5.3 模块一：30 秒破冰（3 个训练）低延迟实现

| 训练项目 | 交互与采集机制 | AI / 算法判定方案 | 单次成本 |
| :--- | :--- | :--- | :--- |
| **1. 指物乱叫** *(M01)* | 每 2.5s 闪现一张物品图（共 10~12 词），持续录音 | 端侧 VAD 根据闪卡时间戳精准算出每张卡的**平均反应延迟（ms）**；30s 结束后送 1 次短 ASR 转写词汇列表，后端轻量规则/Qwen-Flash 判定是否出现原物品词或连续同类定式 | ~¥0.007 |
| **2. “落地收尾”朗读** *(M24)* | 展示 3~4 句极简日程短句，用户逐句朗读并在句尾吐气停顿 1s | **纯端侧 0 延迟模式（默认）**：端侧 VAD 校验识别到 3~4 个独立发声段且每段末尾停顿 `≥ 0.8s`，即刻触发正反馈；可选用短 ASR 二次确认零填充词 | **¥0**（或 ¥0.007） |
| **3. 绕口令开嗓聚焦** *(M02)* | 1 句中等难度绕口令，30s 内连读 3 遍 | 30s 音频送入 ASR，后端将识别文本转拼音序列，与标准绕口令拼音做 **Levenshtein 编辑距离**，直接算出**咬字清晰度百分比** | ~¥0.007 |

### 5.4 模块二：90 秒即兴实战与“伪实时”追问控场

- **1. 随机词盲盒演讲（M06） & 2. 结构框架卡快答（M07）**：
  - 5 秒倒计时读题后自动开启 90 秒录音；界面随时间推进轻量高亮结构路标（如 `What -> So what -> Now what`），但不强制打断用户。
  - 评估重点：前 10 秒文本是否直接切题（降落伞切入 / BLUF）、三要素时间分配比例是否失衡。
- **3. AI 追问与控场对练（M09 / M10 / M19）——低成本“伪实时”设计**：
  - **子模式 A（先热爱后姓名 M09）**：纯 90s 录音，LLM 识别“热爱表达段”与“报姓名句”各自所在的句子编号，对比两段间的 `f0_iqr` 语调变化与钩子位置。
  - **子模式 B（突发词接入 M10）**：第 40 秒前端触发震动+弹窗注入随机词（如`“咖啡杯”`），前端记录精确事件时间戳 `inject_at_ms = 40000`；后端检查 `40s~52s` 窗口内是否出现该词及语义过渡是否自然。
  - **子模式 C（AI 打断控场 M19）**：MVP 阶段**不接入昂贵的全双工 Realtime API**，改为在客户端预先加载 1 段 3 秒的 TTS 模拟插话音频（如*“等一下，我打断一下，你说的这个方案预算怎么解决？”*）。第 35~45 秒时前端暂停录音（或静音麦克风避免回声）、播放插话音频、同时记录 `interrupt_end_ms`，随即恢复录音；后端重点分析插话之后 15 秒内用户是否使用了**“肯定 + 提炼复述（Paraphrase）+ 拉回主线”**策略。

### 5.5 模块三：60 秒 AI 切片反馈与切片对齐算法

#### 1. 四项量化指标的双维计算分工

| 指标 | 计算主体 | 算法 / Prompt 实现逻辑 |
| :--- | :--- | :--- |
| **1. 流畅度** | 规则 + DSP（100% 确定性） | 填充词词典统计 ASR 原始输出中的 `um/uh/那个/然后/就是/其实` 频次；结合端侧 VAD 统计有效句间停顿（`0.5s~1.5s`）占比 |
| **2. 结构分** | LLM（语义理解） | 基于题目/框架卡，检查前 15 秒切题度、结构路标完整性、是否冗长铺垫（“造钟式啰嗦”） |
| **3. 气场检测** | 规则初筛 + LLM 复核 | 规则扫描前 15 秒文本是否命中“预先道歉”模式（`没准备好/有点紧张/不好意思/瞎说`），交由 LLM 结合语境确认是否触发**红牌提醒** |
| **4. 声音活力** | 端侧 DSP + ASR 时间戳 | **净语速** = 总字数 / 有效发声分钟（理想区 `180~240 字/分`）；**音调起伏** = 端侧 `f0_iqr` 与 `rms_std` 归一化评级（偏平 / 适中 / 紧张飙高） |

#### 2. 精确音频切片截取算法（句子编号映射 + 静音谷底吸附）

为解决大模型直接输出秒数飘移的问题，采用**间接索引法**：
1. 后端按标点与 `> 400ms` 停顿将 ASR 结果切分为带编号和精确起止毫秒的句子表：`S[1] (0.5s~4.2s)`, `S[2] (4.8s~9.1s)`……
2. LLM 只被要求返回 **高光句编号（`highlight_ids: [3, 4]`）** 和 **待优化句编号（`improve_ids: [7]`）**，合并长度控制在 `5~10 秒`。
3. 后端查表得出原始边界 `[raw_start_ms, raw_end_ms]`，随后在端侧上传的 `silence_segments` 中搜索距 `raw_start_ms` 和 `raw_end_ms` `±350ms` 内最近的静音谷底作为最终裁剪边界 `[clip_start_ms, clip_end_ms]`，确保起止干净利落、绝不切字。

---

## 6. 数据模型与存储生命周期（Supabase）

### 6.1 核心表结构（PostgreSQL）

```sql
-- 1. 用户档案与游戏化进度
create table profiles (
  id uuid primary key references auth.users(id),
  nickname text,
  current_streak int default 0,
  longest_streak int default 0,
  streak_freeze_left int default 1,       -- 每周1次免断签卡
  xp_agility int default 0,               -- 临场敏捷度
  xp_structure int default 0,             -- 逻辑结构力
  xp_composure int default 0,             -- 控场稳健度
  daily_quota_used int default 0,
  quota_reset_date date default current_date,
  created_at timestamptz default now()
);

-- 2. 每日训练组合与练习记录
create table practice_sessions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references profiles(id) not null,
  session_date date default current_date,
  warmup_type text not null,              -- M01 / M24 / M02
  warmup_metrics jsonb,                   -- {"avg_latency_ms": 780, "accuracy": 0.94}
  practice_type text not null,            -- M06 / M07 / M09 / M10 / M19
  prompt_payload jsonb not null,          -- 题目词、框架卡、突发词/打断时间点
  transcript_segments jsonb not null,     -- 保留填充词的带时间戳句子列表
  acoustic_summary jsonb not null,        -- 语速、停顿比、F0均值/IQR、RMS方差
  ai_feedback jsonb not null,             -- 4维评分、预先道歉红牌、改写示范文本
  highlight_clip_url text,                -- 高光切片(5~10s)存储路径
  improve_clip_url text,                  -- 待优化切片(5~10s)存储路径
  reflection_good text,                   -- 微自省：今天做得最好的1点
  reflection_next_focus text,             -- 微自省：明天想改进的1个词/维度
  created_at timestamptz default now()
);

-- 3. 周度 5 分钟成长对比报告
create table weekly_reports (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references profiles(id) not null,
  week_start date not null,
  summary_metrics jsonb not null,         -- 周初 vs 周末 4项指标变化
  highlight_compare jsonb not null,       -- 周初 vs 周末切片对比引用
  ai_weekly_advice text not null,
  created_at timestamptz default now(),
  unique (user_id, week_start)
);
```

### 6.2 音频存储生命周期控制

- **90 秒完整原始音频**：**不入持久化对象存储**。仅在内存中完成 ASR 与 2 段切片提取后立即释放（用户如需当场回放某一段，端侧本地保留临时 Blob 直至关闭页面）。
- **5~10 秒双切片**：压缩为 MP3/Opus（每段约 `30~80KB`）存入 EdgeOne Blob / Supabase Storage，供用户周末“成长对比卡”回听；单用户练满一年（~730 条切片）总占用仅约 **40MB**，彻底消除存储成本焦虑。

---

## 7. AI 评估 Prompt 设计与工程护栏

### 7.1 评估输入结构（传给 DeepSeek-V3.2 的核心 User Payload）

```json
{
  "mode": "Framework Challenge (What - So what - Now what)",
  "topic": "临时被老板要求汇报项目进度",
  "rules_check": {
    "filler_words_count": 6,
    "filler_details": ["那个(3)", "然后(2)", "um(1)"],
    "pre_apology_candidates": [{"sentence_id": 1, "phrase": "不好意思我刚看到消息有点紧张"}]
  },
  "acoustic_metrics": {
    "speech_rate_cpm": 268,
    "valid_pause_ratio": 0.06,
    "pitch_variation_level": "high_tense",
    "first_10s_word_count": 42
  },
  "sentences": [
    {"id": 1, "start_s": 0.4, "end_s": 4.1, "text": "不好意思我刚看到消息有点紧张，然后我们这个项目吧……"},
    {"id": 2, "start_s": 4.3, "end_s": 11.2, "text": "那个其实上周进度还行，就是接口联调出了点小问题……"}
  ]
}
```

### 7.2 强制 JSON 输出 Schema 与红线约束

在 System Prompt 中明确注入产品红线（**绝不做背稿打分，奖励结构清晰度、临场自然度与有效停顿；输出禁止复写原文，仅引用 `sentence_id`**）：

```json
{
  "scores": {
    "fluency": 72,
    "structure": 65,
    "presence": 55,
    "vocal_energy": 78
  },
  "pre_apology_alert": {
    "triggered": true,
    "sentence_id": 1,
    "feedback": "开场先说“有点紧张”会引导听众放大你的失误，建议直接用结论开局。"
  },
  "structure_check": {
    "bluf_first_10s": false,
    "missing_parts": ["Now what（下一步行动请求）"],
    "comment": "前10秒在铺垫背景，建议第一句直接给出当前整体状态与卡点。"
  },
  "clips": {
    "highlight": {
      "sentence_ids": [5],
      "reason": "这一句用“因此我们需要……”清晰给出了方案对比，节奏稳健。"
    },
    "improve": {
      "sentence_ids": [1, 2],
      "issue": "开场预先道歉叠加连续填充词，前10秒未进入主题。",
      "rewrite_demo": "目前项目整体进度80%，核心卡点在支付接口联调，今天需要研发团队协助确认联调排期。"
    }
  }
}
```

---

## 8. 成本测算、安全防刷与 4 周落地排期

### 8.1 MVP 成本模型测算（国内 Serverless + API 路线）

以 **100 名日活种子用户、每人每天完成 1 次完整 3 分钟闭环（月均 3,000 次）** 测算：

| 成本项 | 单次用量 | 单价参考 | 单次成本 | 100 DAU 月成本 |
| :--- | :--- | :--- | :--- | :--- |
| **30s 破冰 ASR**（按 M01/M02 触发 66% 计，M24 走纯端侧 ¥0） | ~20 秒 | ¥0.00022 / 秒（百炼 Fun-ASR） | ¥0.0044 | ¥13.2 |
| **90s 实战 ASR**（保留填充词+词时间戳） | 90 秒 | ¥0.00022 / 秒 | ¥0.0198 | ¥59.4 |
| **20s 微自省 ASR**（语音输入） | 20 秒 | ¥0.00022 / 秒 | ¥0.0044 | ¥13.2 |
| **Text LLM 结构化评估**（DeepSeek-V3.2 / Qwen-Flash） | In 1.5K / Out 450 tokens | 约 ¥2~4 / ¥3~6 每百万 tokens | ~¥0.005 | ¥15.0 |
| **周度成长报告**（每周日 1 次） | In 3K / Out 800 tokens | ~¥0.01 / 次（每月 400 次） | — | ¥4.0 |
| **EdgeOne Pages + Cloud Functions + Supabase** | 静态 + 函数 + 1GB 存储 | 免费版配额全覆盖 | ¥0 | **¥0** |
| **合计** | — | — | **~¥0.034 / 次** | **约 ¥105 / 月** |

> **实测补充**：叠加阿里云百炼 / 火山引擎新用户免费语音时长包与大模型免费 Token 额度，**MVP 上线前 1~2 个月的实际现金支出可控制在 0~50 元之间**。

### 8.2 防刷与稳定性保障

1. **三层限流防护**：
   - EdgeOne 边缘层配置单 IP 频控；
   - Supabase Auth 鉴权，Cloud Functions 校验 JWT；
   - `profiles.daily_quota_used` 限制 MVP 免费用户每日最多发起 3 次完整实战分析。
2. **音频合法性门槛**：前端及 Cloud Function 入口均校验文件大小（`10KB < size < 2MB`）及有效语音时长（`≥ 8s`），阻断空音频与恶意大包。
3. **周报按需懒生成**：仅在周日用户打开“本周复盘”页面时按需触发生成并落库缓存，不为沉默用户产生无效推理费用。

### 8.3 4 周 MVP 落地里程碑

| 周期 | 核心交付物 | 关键验证指标 |
| :--- | :--- | :--- |
| **Week 1：本地 Python 管线验证** | `prototype-py/` 跑通“端侧参考特征 + Fun-ASR 保留填充词 + 切片谷底吸附 + DeepSeek JSON 评估” | 内部 10 条样本实测：填充词召回率 > 90%，切片边界无截字 |
| **Week 2：EdgeOne 骨架 + 破冰上线** | 绑定个人域名部署 Next.js PWA + Supabase Auth + Cloud Functions；上线 30s 破冰 3 个训练与能量环 UI | iOS Safari / Android Chrome / 微信浏览器录音全兼容通过 |
| **Week 3：90s 实战与 60s 切片反馈** | 接入 M06/M07/M09/M10/M19 五种实战交互 + 4 维仪表盘 + 2 段原声切片播放器 + 20s 微自省 | 提交至反馈生成端到端耗时 `< 6 秒` |
| **Week 4：周报与种子用户灰度** | 上线连胜 Streak / 免断签卡 / 三维能力雷达 + 周日 5 分钟对比卡；邀请 20~50 名种子用户内测 | 观测核心假设：**第 7 日留存率**与**切片回听完成率** |

---

## 9. V1.1 演进预留接口（混合接入原生音频模型）

当 MVP 留存得到验证后，架构无需推翻即可平滑升级：
1. **端侧 App 迁移**：新建 `apps/mobile`（Expo React Native），直接复用 `packages/core` 与现有 Cloud Functions / Supabase 后端，接入原生端侧回声消除（AEC）。
2. **混合多模态升级**：在 `practice/analyze` 管线中新增并行旁路，对特定关卡（如 `M09 先热爱后姓名`、`M20 高压角色扮演`）抽样调用 **`qwen3.8-omni-flash`** 或 **`gemini-3.8-flash`**，在不牺牲 ASR 切片精确度的前提下，补足对“真诚度、微颤抖、情绪感染力”的原生听觉评估。
