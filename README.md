# 文枢（PaperForge v2.7.0）· 通用多智能体学术写作工作台

[![CI](https://github.com/sj204413148-cpu/paperforge-web/actions/workflows/ci.yml/badge.svg)](https://github.com/sj204413148-cpu/paperforge-web/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)

**在线体验**：[https://paper.careerloom.app/](https://paper.careerloom.app/) · 支持**免登录示例工作台预览**与**样例 Word（`.docx`）直接下载**（含封面、目录域、三线表、原生 OMML 公式与 GB/T 7714 参考文献）。

基于五阶段状态机（`plan → literature → write → review → edit`）构建的通用多智能体科研写作系统，支持**内置异步多智能体 (Mode A)** 与 **外部 Agent 标准协议 (Mode B)** 双模式无缝混用，并内置 **Local 单机模式 / Web 公网多用户 SaaS 模式** 一键切换。

## 界面预览

| 首页介绍与免登录体验 | 五阶段工作台与实时编辑器 |
| --- | --- |
| ![文枢首页](docs/screenshots/landing-desktop.png) | ![文枢工作台](docs/screenshots/workspace-desktop.png) |

## v2.7.0 更新亮点

- **免注册信任转化**：新增公开只读 `/api/v1/sample/preview` 与 `/api/v1/sample/docx`，访客无需注册即可预览示例论文、GB/T 7714 参考文献与质检报告，并直接下载真实排版 Word 样稿。
- **工程模块化重构**：拆解 `exporter.py`（独立 `exporter_docx_xml.py` / `exporter_markdown.py`）与 `web/css/app.css`（并行加载 `tokens.css` / `landing.css` / `workspace.css`），兼顾零构建与可维护性。
- **费用透明与快捷预设**：积分弹窗新增常见篇幅消耗估算表与当前余额可写篇数测算；BYOK 新增 **智谱 GLM** 与 **OpenRouter** 一键预设（自动填充 Base URL 与协议）。
- **可控感与交付体检**：运行控制台实时显示已用时长、阶段进度与预计剩余时间；章节编辑区新增「🔁 仅重写此章」；导出页顶部新增极简 4 项交付前体检摘要。
- **公网生产防护与 CI 门禁**：Nginx 新增登录/注册/发码 `limit_req_zone` 速率限制；新增轻量 Webhook 错误告警模块 `alerts.py`（支持通用 JSON / 飞书 / 钉钉）；CI 新增全仓库版本同步校验、Redis 7 + ARQ 队列冒烟与 Playwright 浏览器冒烟测试。
- **移动端体验优化**：首页新增移动端「直达登录 ↓」入口，手机端写作区补充温和提示条，保持 390×844 零横向溢出。

---

## Web 公网模式

通过 `DEPLOY_MODE=web` 开启对外开放能力（详见 [deploy/DEPLOY.md](deploy/DEPLOY.md)）：

- **账号与邮箱验证码**：支持邮箱 + 密码登录注册，内置 6 位 SMTP 邮箱验证码（SHA-256 哈希存储、60s 发送冷却、防爆破限次作废）。
- **预设管理员自动初始化**：通过 `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_USERNAME` 环境变量在首次启动时自动创建或提权管理员。
- **动态管理端后台**：管理员登录后可通过顶栏 **「🛡 管理后台」** 实时调控**新用户初始赠送额度**、最低启动额度、开放注册开关、强制邮箱验证开关，并在线热改平台引擎与五阶段独立通道（无需重启）。
- **混合大模型与 BYOK 加密**：平台可配置默认模型并按实际 Token 原子扣减积分账本；同时支持用户开启自有 API Key（Fernet 加密存储 + 公网 HTTPS/SSRF 严格防护，走自有 Key 免扣积分）。
- **外部 Agent 令牌 (PAT)**：支持在 Web 端生成 `pf_live_...` 令牌供外部 Agent 客户端或自动化脚本调用 `/api/v1/*`。
- **持久化任务队列与断线续看**：`SQLAlchemy 2.0`（Local SQLite WAL / Web PostgreSQL 16）+ `Redis 7` + `ARQ Worker`，任务与事件全落库，刷新/断线自动凭 `after=seq` 续看 SSE 进度。
- **Docker Compose 一键部署**：开箱包含 `nginx + api + worker + postgres + redis` 全栈编排（见 [docker-compose.yml](docker-compose.yml) 与 [.env.web.example](.env.web.example)）。

---

## 核心特性

- **双模式无缝协作**
  - **Mode A（内置异步多智能体）**：配置 OpenAI 兼容 API（DeepSeek / 智谱 GLM / 通义千问 / 硅基流动 / OpenRouter / OpenAI / Moonshot / Ollama 等）后，可在 Web 界面一键或分阶段运行；支持五阶段独立地址、密钥、模型与双协议（Responses / Chat Completions）自动适配。
  - **Mode B（外部 Agent 协议）**：任意阶段均可拉取结构化 Prompt（`/api/v1/projects/{id}/stages/{stage}/prompt` 或 `/tasks`），交由任意外部多对话 Agent 或脚本客户端执行后再回写提交，与 Web 界面共享同一套状态机与质检引擎。
- **真实文献防幻觉**
  - 异步并发检索 OpenAlex、Crossref 与可选的 Semantic Scholar；支持知网 / 万方 / 维普表格行、BibTeX/RIS/GB/T 7714 题录与 DOI 优先去重。
  - 正文仅允许使用已选文献编号；支持断流 `incomplete` 保护不覆盖原稿、自动清理越界角标并按正文首次出现顺序重排文献表（GB/T 7714-2015）。
- **规范排版导出**
  - **Word (`.docx`)**：A4 页面、封面、中英文摘要与关键词、自动目录域、内置 `Heading 1/2/3` 样式、上标引用 `[n]`、原生 OMML 数学公式、学术三线表、GB/T 7714 参考文献与页脚页码。
  - **Markdown (`.md` / `.zip`)**：支持内嵌 Base64 图与 `./figures/` 相对路径图文包导出。

---

## 快速开始

### Windows 一键启动

双击运行 [`start.bat`](start.bat)（自动创建 `.venv`、安装依赖并打开 <http://127.0.0.1:8848>）；停止服务双击 [`stop.bat`](stop.bat)。

### 命令行启动

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m uvicorn paperforge.api:app --host 127.0.0.1 --port 8848
```

也可通过 CLI 入口启动：

```powershell
.venv\Scripts\paperforge.exe serve --host 127.0.0.1 --port 8848
```

---

## 配置说明（可选）

未配置 API Key 时仍可正常使用项目管理、真实文献检索、知网粘贴导入、手动写作、Mode B 外部协作、一致性检查与 Word/Markdown 导出。

方式一：点击 Web 界面右上角 **「⚙ 模型与数据源」**（保存至 `data/config.json`，已加入 `.gitignore`）。

方式二：复制 `.env.example` 为 `.env` 并填写：

```ini
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=sk-your-key
LLM_MODEL=gpt-4.1
# 可选：auto（默认，优先 Responses /v1/responses，兼容 Chat Completions）| responses | chat_completions
LLM_API_FORMAT=auto
LLM_TIMEOUT=120
LLM_MAX_CONCURRENCY=3

OPENALEX_MAILTO=you@example.com
CROSSREF_MAILTO=you@example.com
```

配置优先级：**系统环境变量 > `.env` > `data/config.json` > 默认值**。

---

## 运行测试

```powershell
.venv\Scripts\python.exe -m ruff check src tests
.venv\Scripts\python.exe -m pytest tests -v
```

测试使用独立临时数据目录（`PAPERFORGE_DATA_DIR`）与 Mock LLM，不污染本地项目数据库，也不消耗外部 API 额度。
