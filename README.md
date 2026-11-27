# RAG 会话记忆压缩

`rag-memory-compression`

支持日常 AI 对话和资料问答的 RAG 工作台。同一会话可以闲聊，也可以围绕已上传资料连续追问，查看召回片段和回答引用。**项目重点是按 token 预算压缩会话历史，让长对话能继续使用早期的重要信息。**

**FastAPI + Vue 3 + LangChain + Qdrant。** 文档版本、会话和引用保存在 SQLite，向量索引默认在本地落盘。新建会话时可选滚动摘要或 Mem0，默认使用滚动摘要。

## 首版工作流

1. 在知识库里上传 TXT、Markdown 或文字版 PDF。系统按结构切片，每片最多 **512 token**、目标重叠 **64 token**，PDF 按页切分。片段单独向量化并建立索引，保留对应原文位置。切片参数在文档页只读展示。
2. 新建会话，直接聊天或提问。系统自动选择对话方式。资料问题会检索当前知识库并支持追问改写，回答下方可查看全部召回片段和实际引用。空知识库也可以闲聊，明确要求查资料时会提示缺少资料。
3. 连续追问。当前会话历史超过 **6,000 token** 时压缩，目标约 **3,000 token**，优先保留最近 **4 轮**原文。
4. 重新打开会话。用户可以查看完整聊天记录并继续提问，系统从已保存的摘要进度恢复。

## 会话记忆压缩

- **按预算触发。** 历史在预算内时直接使用，超过预算时才调用摘要模型。历史预算控制传入模型的会话内容，系统指令、检索片段和本轮问题另外计入实际输入用量。
- **增量压缩早期历史。** 滚动摘要用已有摘要和移出近期窗口的原文更新摘要。Mem0 保存可检索的早期要点，每轮按问题召回并与近期原文一起使用。
- **逐条查看原话。** 在记忆详情中展开要点，可回看支持它的用户或助手原话，并跳到对应消息。资料出处仍可从助手原消息中的引用打开。
- **保留完整记录。** 完整消息独立保存，供用户回看和对照验证。摘要成功保存后推进覆盖位置，避免把尚未处理的消息算入摘要进度。

## 技术选型

| 环节 | 技术 |
| --- | --- |
| 前端 | Vue 3 + Vite，深色工作台展示文档、问答和 RAG 过程 |
| 后端 | FastAPI，文档入库、会话管理和流式问答接口 |
| 文档 RAG | LangChain，组织文档处理、追问改写、检索和问答 |
| 向量库 | Qdrant，保存切片向量和检索所需的元数据 |
| 持久化 | SQLite，保存文档原件与版本、会话、摘要和链路记录 |
| 模型 | 百炼 `qwen-plus` 和 `text-embedding-v4`，向量默认 1024 维 |

## 本地启动

在项目根目录打开两个 PowerShell 窗口。Python 3.11 及以上，Node.js 20 及以上。

**后端**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

后端优先从环境变量读取 `DASHSCOPE_API_KEY`。在 Windows 上也可从 `C:/ProgramData/FastAPIProject/.env` 读取该字段，或用 `RAG_PROVIDER_ENV` 指定已有配置文件路径。初次切片或统计 token 时，`tiktoken` 会缓存 `cl100k_base` 编码表。FastAPI 接口文档在 `http://127.0.0.1:8000/docs`。

**前端**

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

打开终端显示的本地地址，默认 `http://127.0.0.1:5173`。Vite 将 `/api` 转发给 `http://127.0.0.1:8000`。后端使用其他地址时，通过 `RAG_API_ORIGIN` 设置代理目标。

| 后端环境变量 | 默认值或用途 |
| --- | --- |
| `RAG_DATA_DIR` | `backend/data`。SQLite 和本地 Qdrant 使用同一数据目录 |
| `LOG_DIR` | 默认 `backend/logs`，按通道和日期保存 UTF-8 文本日志 |
| `LOG_LEVEL` | 终端最低日志级别，默认 `INFO` |
| `RAG_CHAT_MODEL` | `qwen-plus` |
| `RAG_AUXILIARY_MODEL` | 分流、追问改写与摘要默认使用 `RAG_CHAT_MODEL` |
| `RAG_EMBEDDING_MODEL` | `text-embedding-v4` |
| `RAG_EMBEDDING_DIMENSIONS` | `1024`。换向量模型时，需要为文档重新建索引 |
| `QDRANT_URL` | 可选。省略时使用本地落盘的 Qdrant |

## 项目导航

| 位置 | 内容 |
| --- | --- |
| `backend/app/` | FastAPI 服务、业务模块和模型适配 |
| `backend/tests/` | 自动化测试 |
| `backend/scripts/evals/` | 评测入口和运行工具 |
| `frontend/` | Vue 工作台和接口客户端 |
| [后端项目说明](./backend/README.md) | 目录、日志和运行约定 |
| [后端架构与存储](./backend/docs/python后端架构与存储.md) | 模块、SQLite 表、向量索引和 SSE 约定 |
| [首版需求](./docs/pythonRAG会话记忆压缩需求.md) | 功能规则、默认参数和验证场景 |
| [功能验收与样例](./docs/python会话与知识库功能验收.md) | 上传测试资料，验证对话、召回、文档维护和记忆压缩 |

**本地文件位置**

| 位置 | 用途 |
| --- | --- |
| `backend/.venv/` | 后端 Python 虚拟环境 |
| `backend/data/` | 应用运行数据，默认包含 SQLite 的 `app.db` 和 Qdrant 的 `qdrant/` |
| 系统临时目录 | 单次验证产生的数据库和评测输出 |
| `backend/data/datasets/` | 固定评测数据，保留的报告和历史归档 |
| `backend/logs/` | 应用日志，按通道分目录 |

在项目根目录运行后端测试。

```powershell
.\backend\.venv\scripts\python.exe -B -m pytest backend/tests
```

## 如何验证压缩效果

黄金集 v1 包含 **12 条中文虚构会话、30 个检查点**。在 `backend` 目录执行以下命令。真实评测使用现有百炼配置，每次运行默认在系统临时目录的 `githubpro-evals/` 下创建独立的输出目录。

```powershell
.\.venv\scripts\python.exe -B -m scripts.evals validate
.\.venv\scripts\python.exe -B -m scripts.evals run --mode replay --strategy full recent rolling mem0 --repeats 3
.\.venv\scripts\python.exe -B -m scripts.evals run --mode e2e --strategy full recent rolling mem0 --repeats 3
```

固定回放给各组相同的标准历史和文档证据，检查压缩后的条件记忆和引用。真实会话走本地流式问答，测量各组的首段正文延迟、完整保存耗时和实际模型用量。输出目录包含运行清单、逐轮记录、中文评测报告和本次产生的数据库。需要保留结果时，用 `--output` 指定应用数据目录之外的新目录。可用 `--case budget_changes --repeats 1` 定向重跑主场景。
