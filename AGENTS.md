# AGENTS.md — iTALK 协作开发与文档维护契约

> 本文件面向所有参与 **即席（iTALK）** 开发的开发者与 AI 编程助手，定义代码工程规范与**文档同步维护机制**。每次提交代码前请对照检查。

---

## 1. 核心产品与工程红线

1. **绝不做“背稿打分”**：所有 AI Prompt 与评分规则必须奖励结构清晰度（BLUF/WSN）、临场自然度、有效停顿与气场稳健，禁止要求逐字复述标准稿。
2. **绝不丢失口语填充词**：ASR / 多模态音频转写必须保留中英文填充词（`那个/然后/就是/嗯/um/uh/like/you know` 等），禁止开启静默顺滑。
3. **单一模型配置源**：所有模型端点与密钥只能通过根目录 [model_selection.py](./model_selection.py) 读取 `.env`，禁止硬编码模型地址或将 `.env` / 真实 API Key 写入代码、文档、测试日志或 Git 提交。
4. **验证优先于声明**：每次修改后端 DSP、AI 评估管线或核心交互后，必须实际运行 `uv run pytest` 或浏览器实测确认通过后再提交。

---

## 2. 文档维护机制（Docs-as-Code 触发矩阵）

本项目坚持 **单一事实源（SSOT）** 与 **同提交同步（Sync in Same Commit）**：代码改动完成后，必须依据下表同步更新受影响的文档，禁止仅改代码不改文档。

| 当你修改了以下内容… | 必须同步检查并更新的文档 | 更新要点 |
| :--- | :--- | :--- |
| `.env.example`、`model_selection.py`、`ai_clients.py` | [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md) | 更新“模型 API 可用性矩阵”、双通道路由逻辑、实测约束（如 Data URI、推理 Token 预算） |
| `audio_dsp.py`、`evaluator.py`、`db.py`、`main.py` | [iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md)、[iTALK_Scoring_XP_Level_Design.md](./iTALK_Scoring_XP_Level_Design.md)、[iTALK_Achievement_System_Design.md](./iTALK_Achievement_System_Design.md)、[iTALK_Economy_Items_Energy_Design.md](./iTALK_Economy_Items_Energy_Design.md) | 同步 DSP 指标定义、评分/XP/等级公式、28 项成就树规则、道具经济规则、API 路由或表结构变更 |
| `static/styles.css`、`static/index.html`、`static/app.js` 或 UI 流程 | [design.md](./design.md)（+ 重大改版同步 Figma `PkdHtlqxR0W29XvOcP9EkQ`） | 同步 Design Tokens、页面清单、交互状态及“变更记录”表 |
| `auth.py`，或 `db.py` / `main.py` 中的用户、游客、邀请名额、登录会话、限额与并发预算逻辑 | [iTALK_User_System_Design.md](./iTALK_User_System_Design.md)、[iTALK_MVP_Tech_Architecture.md](./iTALK_MVP_Tech_Architecture.md) | 同步角色矩阵、注册/登录/找回/审批流程、游客规则、席位与防抢注策略、LLM 并发槽/预算/attempt 机制、表结构、API 与错误码、环境变量及验收清单；架构文档只保留摘要并链接 SSOT |
| `curriculum.py` 新增/调整训练方法（M01–M32）或 MVP 范围 | [iTALK_MVP.md](./iTALK_MVP.md)、[iTALK_Training_Methods_DB.md](./iTALK_Training_Methods_DB.md) | 更新方法状态（`✅ MVP已入选` / `⏳ 迭代候选`）与玩法机制描述 |
| 完成一个阶段里程碑、新功能、重要 Bug 修复或实测结论 | [CHANGELOG.md](./CHANGELOG.md)、[README.md](./README.md) | 在 `CHANGELOG.md` 追加结构化条目，更新 `README.md` 进度勾选与启动命令 |

---

## 3. 文档编写规范

1. **避免信息重复**：不要在多个文档里复制粘贴同一张架构表或 Token 表——只在 SSOT 主文档维护完整内容，其他文档用相对链接引用（如 `[design.md](./design.md)`）。
2. **标注更新时间**：修改核心文档时，同步更新文档顶部的 `最后更新：YYYY-MM-DD`（以及 `design.md` 底部的变更记录表）。
3. **写实测结论，不写臆测**：涉及模型准确率、延迟、接口格式、浏览器兼容性的描述，必须基于真实运行结果标注。
4. **密钥与运行时数据零污染**：文档中只允许出现环境变量名（如 `OMNI_API_KEY`），严禁粘贴真实密钥；`prototype-py/data/`、`prototype-py/.venv/` 必须保持在 `.gitignore` 中。

---

## 4. Commit 前自检清单

执行 `git commit` 与 `git push` 前，确认以下 5 项：

- [ ] `git status` 中不包含 `.env`、真实密钥、`prototype-py/data/` 或临时调试脚本
- [ ] 相关单元测试与端到端测试已通过（`cd prototype-py && uv run pytest`）
- [ ] 已对照第 2 节“文档触发矩阵”同步更新受影响的 `.md` 文档
- [ ] 若涉及面向用户的改动或里程碑推进，已在 [CHANGELOG.md](./CHANGELOG.md) 追加条目
- [ ] Commit message 清晰概括本次改动范围（代码 + 文档）
