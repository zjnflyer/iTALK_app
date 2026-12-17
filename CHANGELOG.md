# Changelog

本项目重要功能交付、架构演进、设计迭代与实测验证记录均归档于此，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

---

## [Unreleased]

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
