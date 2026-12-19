# 即席（iTALK）— 每天 3 分钟的 AI 即兴表达健身房

> **当前阶段**：`Stage 1 · 本地全功能原型已验证`（支持中文与英文即兴表达闭环 + 外挂式测试模式）  
> **最后更新**：`2026-12-19`  
> **Figma 设计稿**：[iTALK — MVP Mobile UI v3.0](https://www.figma.com/design/PkdHtlqxR0W29XvOcP9EkQ?node-id=8-36)

基于斯坦福沟通专家 Matt Abrahams 的 **“练习（Practice）+ 自省（Reflect）+ 反馈（Feedback）”** 闭环，通过 **30 秒破冰 → 瞬时正反馈 → 90 秒即兴实战 → 60 秒 AI 双切片反馈与微自省**，帮助表达者在无背稿压力下建立临场自信。

---

## 1. 文档导航与单一事实源（Single Source of Truth）

仓库所有文档均按职责切分，遵循**“一份信息只在一个主文档中定义，其他文档通过链接引用”**原则：

| 文档 | 定位（SSOT 职责边界） | 适用读者 / 维护触发时机 |
| :--- | :--- | :--- |
| **[README.md](./README.md)** | 项目总览、当前进度、本地启动命令、文档索引 | 入口总览；里程碑推进或目录结构变化时更新 |
| **[iTALK_MVP.md](./iTALK_MVP.md)** | 产品定义、3 分钟闭环规则、MVP 功能范围与红线边界 | 需求变更、增减训练模块或调整产品边界时更新 |
| **[iTALK_Training_Methods_DB.md](./iTALK_Training_Methods_DB.md)** | 32 项表达训练方法原子库与迭代路线池（M01–M32） | 新增训练方法、调整 MVP 入选/迭代状态时更新 |
| **[iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)** | 模型 API 实测可用性、双通道路由、声学 DSP、数据表结构、部署方案 | 修改 `.env.example` / `model_selection.py`、AI 管线、DSP 算法或数据库表结构时更新 |
| **[design.md](./design.md)** | 移动端 UI/UX 设计规范、Design Tokens、页面交互与 Figma 映射 | 调整视觉令牌、页面结构、交互状态或更新 Figma 稿时更新 |
| **[CHANGELOG.md](./CHANGELOG.md)** | 按版本/日期记录功能交付、实测验证与修复历史 | 每次有意义的功能开发、体验优化或架构升级后追加 |
| **[AGENTS.md](./AGENTS.md)** | AI 协作与项目文档同步维护契约（触发矩阵 + 提交前检查清单） | 协作流程或工程护栏调整时更新 |

---

## 2. 当前项目进度总览

- [x] **产品设计与训练方法库**：完成 3 分钟闭环规格与 32 项训练方法评级（`M01–M32`）。
- [x] **模型 API 实测与弹性路由**：对齐 [model_selection.py](./model_selection.py) 与 `.env`，实测打通 `qwen3.8-omni-flash`（原生音频保真转写 + 听觉诊断）与 `deepseek-v4.1-flash`（JSON 结构化评估），预留 StepFun `stepaudio-2.5-asr` 自动切换位。
- [x] **移动端 UI 设计 v1**：完成 Figma 5 大核心页面 + `iTALK Tokens` 变量体系，同步维护 [design.md](./design.md)。
- [x] **阶段一本地全功能原型（`prototype-py/`）**：
  - 完整实现 3 项 30s 破冰（`M01` / `M24` / `M02`）+ 5 项 90s 实战（`M06` / `M07` / `M09` / `M10` / `M19`）+ 4 维仪表盘 + 气场红牌 + **无 `ffmpeg` 纯 Python `wave` 音文对齐自适应 WAV 切片** + 20s 微自省 + 周复盘对比卡。
  - **UI v3.2 单主色克制重塑与道具经济体系**：在保持个人网站昼/夜暖色基调的前提下，采用 Duolingo 风格单页唯一主色（90/9/1：陶土赤褐 / 鼠尾草绿 / 石板青蓝 / 绛紫 Amethyst）、常驻无边框顶部状态栏（即席能力值 / Streak / 能量值 `5/5`，进入「我的」仅保留紫水晶数量）、原创多层卡通 SVG 图标、3-Tab 导航（「今日 / 周复盘 / 我的」）、横向滑动道具与成就卡及底部购买弹窗（详见 [design.md](./design.md)）。
  - 支持**中文与英文**双语口语（英文填充词、预先道歉规则、WPM/CPM 语速自动适配、M02 中英文绕口令分词对齐）。
  - **外挂式测试模式（Test Mode）**：访问 `/test`（或 `/?test=1` / 设置 `ITALK_TEST_MODE=1` / 按 `Ctrl+Shift+T`）在手机壳外部展开测试控制台，在保证用户版 UI 交互 100% 一致的前提下，支持任选全部训练模式与随机项词库、沙盒账号隔离与场景预设、免麦语音合成/音频直传实测、零 API UI 状态快览、经济道具快捷调参以及 DSP/音文对齐诊断检视。
  - 自动化测试 `12/12` 通过（含中/英真实语音 API 端到端闭环、无 `ffmpeg` 音文对齐、道具与能量值经济体系及测试模式沙盒隔离验证）。
- [ ] **阶段二：线上轻量化部署（`italk.junnianzheng.cc`）**：迁移至腾讯云 EdgeOne Makers（Python/Node Cloud Functions + PostgreSQL + Blob），接入 `ASR_API_KEY`（`stepaudio-2.5-asr`）开展种子用户 7 日留存验证。

---

## 3. 快速开始（Stage 1 本地原型）

### 环境要求
- Python `3.11+`（推荐使用 [`uv`](https://docs.astral.sh/uv/)）
- **无需安装 `ffmpeg`**（前端通过 Web Audio API 直录 `16kHz / 16-bit / Mono` PCM WAV，后端完全使用 Python 标准库 `wave` + `numpy` 完成声学分析与自适应切片，直接兼容 EdgeOne Makers 云函数环境）

### 配置与启动

```powershell
# 1. 复制环境变量模板并填入密钥（.env 已忽略，切勿提交）
Copy-Item .env.example .env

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
- **用户版界面**：`http://127.0.0.1:8765`（体验完整移动端 3 分钟闭环：30s 热身 → 90s 实战 → 60s 切片反馈与微自省）
- **测试模式**：`http://127.0.0.1:8765/test`（或 `/?test=1`，也可用 `$env:ITALK_TEST_MODE="1"` 默认开启，或在页面按 `Ctrl+Shift+T` / 连续点击「即席 iTALK」标题 5 次快速切换）

### 运行自动化验证

```powershell
cd prototype-py
uv run pytest -v -s tests/test_mvp_e2e.py
```

---

## 4. 文档维护机制摘要

为防止“代码跑在前面、文档停在昨天”，本项目采用**“变更即同步（Docs-as-Code）”**机制（完整规范见 [AGENTS.md](./AGENTS.md)）：

1. **同 PR / 同 Commit 同步**：功能或配置改动与对应文档更新在同一次提交中完成，不拖延到“以后补文档”。
2. **变更触发矩阵**：
   - 改模型/环境变量/AI 管线/DSP/数据库 → 同步更新 [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)
   - 改 UI 样式令牌/页面结构/交互流程 → 同步更新 [design.md](./design.md)（重大改版同步更新 Figma）
   - 改训练模块/玩法规则/产品红线 → 同步更新 [iTALK_MVP.md](./iTALK_MVP.md) 与 [iTALK_Training_Methods_DB.md](./iTALK_Training_Methods_DB.md)
   - 任何可感知的新增、修复或验证里程碑 → 追加条目至 [CHANGELOG.md](./CHANGELOG.md)，并更新本文件“当前项目进度总览”
3. **头部元信息约束**：每个核心设计/架构文档顶部保留 `最后更新` 与 `关联文档`，便于快速识别过期内容。
