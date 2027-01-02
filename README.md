# 文枢（PaperForge v2.6.3）· 通用多智能体学术写作工作台（Web SaaS + Local 双模式）

基于五阶段状态机（`plan → literature → write → review → edit`）重构的通用多智能体科研写作系统，支持**内置异步多智能体 (Mode A)** 与 **外部 Agent 标准协议 (Mode B)** 双模式无缝混用，并内置 **Local 单机模式 / Web 公网多用户 SaaS 模式** 一键切换。

---

## Web 公网模式（v2.1 新增）

通过 `DEPLOY_MODE=web` 开启对外开放能力（详见 [deploy/DEPLOY.md](deploy/DEPLOY.md)）：

- **账号与邮箱验证码**：支持邮箱 + 密码登录注册，内置 6 位 SMTP 邮箱验证码（SHA-256 哈希存储、60s 发送冷却、防爆破限次作废）。
- **预设管理员自动初始化**：通过 `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_USERNAME` 环境变量在首次启动时自动创建或提权管理员。
- **动态管理端后台**：管理员登录后可通过顶栏 **「🛡 管理后台」** 实时调控**新用户初始赠送额度**、最低启动额度、开放注册开关、强制邮箱验证开关，并查看平台统计与为用户一键调额（无需重启）。
- **混合大模型与 BYOK 加密**：平台可配置默认模型并按实际 Token 原子扣减积分账本；同时支持用户开启自有 API Key（Fernet 加密存储 + 公网 HTTPS/SSRF 严格防护，走自有 Key 免扣积分）。
- **外部 Agent 令牌 (PAT)**：支持在 Web 端生成 `pf_live_...` 令牌供外部 Agent 客户端或自动化脚本调用 `/api/v1/*`。
- **持久化任务队列与断线续看**：`SQLAlchemy 2.0`（Local SQLite WAL / Web PostgreSQL 16）+ `Redis 7` + `ARQ Worker`，任务与事件全落库，刷新/断线自动凭 `after=seq` 续看 SSE 进度。
- **Docker Compose 一键部署**：开箱包含 `nginx + api + worker + postgres + redis` 全栈编排（见 [docker-compose.yml](docker-compose.yml) 与 [.env.web.example](.env.web.example)）。

---

## 核心特性

- **双模式无缝协作**
  - **Mode A（内置异步多智能体）**：配置 OpenAI 兼容 API（DeepSeek / 通义千问 / OpenAI / Moonshot / Ollama 等）后，可在 Web 界面一键或分阶段运行；每个写作分片拥有独立上下文，支持并发信号量限流、可选分阶段模型覆盖（例如规划/审稿用推理模型，写作用高性价比模型），并通过原生异步 SSE 实时推送事件与动态 Prompt。
  - **Mode B（外部 Agent 协议）**：任意阶段均可拉取结构化 Prompt（`/api/v1/projects/{id}/stages/{stage}/prompt` 或 `/tasks`），交由任意外部多对话 Agent 或脚本客户端执行后再回写提交，与 Web 界面共享同一套状态机与质检引擎。
- **全学科通用，零硬编码**
  - 规划阶段动态生成本项目的 `glossary`（规范术语与混写变体）与 `invariants`（全文一致性约束）；`consistency.py` 仅基于项目自身术语表执行词边界安全的检查与自动统一。
- **真实文献防幻觉**
  - 异步并发检索 OpenAlex、Crossref 与可选的 Semantic Scholar；支持知网 / 万方 / 维普表格行、GB/T 7714 题录与纯题名混合粘贴解析。
  - 正文仅允许使用已选文献编号；支持自动清理越界角标并按正文首次出现顺序重排文献表（GB/T 7714-2015）。
- **规范排版导出**
  - **Word (`.docx`)**：A4 页面、封面、中英文摘要与关键词、打开时自动更新的 Word 目录域、内置 `Heading 1/2/3` 样式、上标引用 `[n]`、Markdown 表格自动转为学术三线表、GB/T 7714 参考文献与页脚页码。
  - **Markdown (`.md`)**：含 YAML Frontmatter、规范层级标题与文末参考文献表。
  - 支持在 `data/templates/` 或界面热插拔自定义学校排版模板 JSON。
- **工程与隐私安全**
  - 发送至大模型前自动脱敏手机号、18 位证件号、10–14 位学号/工号、邮箱与 `姓名：`/`导师：` 字段。
  - 所有文件操作均经过 `safe_child_path()` 校验防路径穿越；内置完整 `pytest` 自动化测试。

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

# 可选：分阶段模型覆盖（留空继承 LLM_MODEL）
# LLM_MODEL_PLAN=deepseek-reasoner
# LLM_MODEL_REVIEW=deepseek-reasoner

OPENALEX_MAILTO=you@example.com
CROSSREF_MAILTO=you@example.com
```

配置优先级：**系统环境变量 > `.env` > `data/config.json` > 默认值**。

---

## 外部 Agent 协议（Mode B）接口流程

基础前缀：`/api/v1`

1. **创建项目**：`POST /api/v1/projects`
2. **规划阶段**：`GET /projects/{pid}/stages/plan/prompt` → `POST /projects/{pid}/stages/plan/submit`
3. **文献阶段**：`GET /projects/{pid}/stages/literature/prompt` → `POST /projects/{pid}/stages/literature/submit`（或粘贴导入 `POST /projects/{pid}/references/paste`）
4. **分片写作**：
   - `GET /projects/{pid}/stages/write/prompt?group_size=2`（别名：`GET /projects/{pid}/tasks?group_size=2`）
   - `POST /projects/{pid}/stages/write/submit`（别名：`POST /projects/{pid}/merge`）
5. **审稿与质检**：
   - `GET /projects/{pid}/quality`（确定性机器质检）
   - `GET /projects/{pid}/stages/review/prompt` → `POST /projects/{pid}/stages/review/submit`
   - `POST /projects/{pid}/fix-terms`（按动态术语表统一表述）
   - `POST /projects/{pid}/renumber`（清理越界角标并重排引用顺序）
6. **统合与导出**：
   - `GET /projects/{pid}/stages/edit/prompt` → `POST /projects/{pid}/stages/edit/submit`
   - `POST /projects/{pid}/export`（`{"format": "docx" | "md", "template": "通用"}`）
   - `GET /projects/{pid}/export/download?format=docx|md`

---

## 运行测试

```powershell
.venv\Scripts\python.exe -m pytest tests -v
```

测试使用独立临时数据目录（`PAPERFORGE_DATA_DIR`）与 Mock LLM，不污染本地项目数据库，也不消耗外部 API 额度。

---

## 目录结构

```text
paperforge-web/
├── src/paperforge/
│   ├── api.py             # FastAPI 主入口、健康探活与中间件
│   ├── auth.py            # JWT(token_version)/Cookie/PAT 鉴权与租户隔离
│   ├── billing.py         # 积分预估、BYOK 路由与原子扣费
│   ├── blob.py            # 统一文件存储与 safe_child_path 防穿越
│   ├── cli.py             # paperforge serve 命令行入口
│   ├── config.py          # 配置优先级与启动校验
│   ├── consistency.py     # 全学科动态术语、重复、引用与文风检测
│   ├── crypto.py          # 密码哈希、Fernet 加密与 DNS Pinning SSRF 防护
│   ├── db_schema.py       # SQLAlchemy 2.0 统一表结构
│   ├── docprofiles.py     # 7 种中文学术文种档案
│   ├── docs_io.py         # .docx/.pdf/.txt/.md 解析与行内 PII 脱敏
│   ├── event_bus.py       # 任务事件总线与 SSE 断线续看
│   ├── exporter.py        # 规范 Word (.docx)、MD 与图文 ZIP 导出
│   ├── llm.py             # 异步 OpenAI 兼容客户端（重试/限流/JSON容错）
│   ├── mailer.py          # SMTP 邮箱验证码发信
│   ├── models.py          # Pydantic v2 数据契约
│   ├── omml.py            # LaTeX → Word 原生 OMML 公式转换器
│   ├── orchestrator.py    # 五阶段状态机、分片、合并与引用重排
│   ├── prompts.py         # 五阶段纯函数 Prompt 构建器
│   ├── ratelimit.py       # Redis Lua / 本地滑动窗口限流
│   ├── runner.py          # Mode A 内置异步多智能体运行器与租约心跳
│   ├── scholar.py         # 异步文献检索与 GB/T 7714 格式化
│   ├── scholar_import.py  # 知网/万方/维普/BibTeX/RIS 粘贴与文件解析
│   ├── storage.py         # SQLite WAL / PostgreSQL 核心持久层
│   ├── storage_users.py   # 用户、令牌、兑换码与原子账本持久层
│   ├── templates.py       # 可插拔排版模板管理
│   ├── worker.py          # ARQ 分布式 Worker 与心跳健康检查
│   └── routes/            # 按领域拆分的 APIRouter（auth/admin/projects/pipeline）
├── migrations/            # Alembic 数据库版本迁移（0001~0004）
├── web/                   # 零构建原生 HTML/CSS/ES Module 工作台
├── deploy/                # Nginx 反代、备份脚本与部署指南
├── tests/                 # pytest 自动化测试套件
├── start.bat / stop.bat   # Windows 一键启停
└── LICENSE                # MIT 协议
```

## 许可

[MIT License](LICENSE)
