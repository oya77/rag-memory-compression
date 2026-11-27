# RAG 会话记忆压缩

`rag-memory-compression`

面向通用文档问答的 RAG 工作台。用户上传资料后，可以查看回答引用的原文，并围绕同一批资料连续追问。**项目重点是按 token 预算压缩会话历史，让长对话能继续使用早期的重要信息。**

**FastAPI + Vue 3 + LangChain + Qdrant。** 文档版本、会话和引用保存在 SQLite，向量索引默认在本地落盘。首版采用滚动摘要，工作台预留 Mem0 策略面板。

## 首版工作流

1. 在知识库里上传 TXT、Markdown 或文字版 PDF。系统按结构切片，每片最多 **512 token**、目标重叠 **64 token**，PDF 按页切分。片段单独向量化并建立索引，保留对应原文位置。切片参数在文档页只读展示。
2. 新建会话并提问。系统支持追问改写和流式回答，引用可点开看原文。资料不足时回答能确认的部分，并说明还缺什么。
3. 连续追问。当前会话历史超过 **6,000 token** 时压缩，目标约 **3,000 token**，优先保留最近 **4 轮**原文。
4. 重新打开会话。用户可以查看完整聊天记录并继续提问，系统从已保存的摘要进度恢复。

## 会话记忆压缩

- **按预算触发。** 历史在预算内时直接使用，超过预算时才调用摘要模型。历史预算控制传入模型的会话内容，系统指令、检索片段和本轮问题另外计入实际输入用量。
- **增量生成摘要。** 用已有摘要和新增的早期消息生成下一版摘要，记录摘要覆盖到哪条消息。模型后续接收「滚动摘要 + 最近几轮原文」。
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
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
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
| `RAG_CHAT_MODEL` | `qwen-plus` |
| `RAG_AUXILIARY_MODEL` | 摘要与改写默认使用 `RAG_CHAT_MODEL` |
| `RAG_EMBEDDING_MODEL` | `text-embedding-v4` |
| `RAG_EMBEDDING_DIMENSIONS` | `1024`。换向量模型时，需要为文档重新建索引 |
| `QDRANT_URL` | 可选。省略时使用本地落盘的 Qdrant |

## 项目导航

| 位置 | 内容 |
| --- | --- |
| `backend/` | FastAPI 服务、业务模块、模型适配和集中测试 |
| `frontend/` | Vue 工作台和接口客户端 |
| [后端架构与存储](./docs/python后端架构与存储.md) | 模块、SQLite 表、向量索引和 SSE 约定 |
| [首版需求](./docs/pythonRAG会话记忆压缩需求.md) | 功能规则、默认参数和验证场景 |

## 如何验证压缩效果

先给「完整历史」与「摘要 + 最近几轮」两组传入相同文档片段，单独测记忆压缩。再允许两组各自改写追问，固定索引、向量模型和 `top_k`，观察完整问答的检索与引用表现。

- **记忆保留。** 多轮之后检查早期条件是否仍能被正确使用。
- **回答依据。** 检查文档事实与所引用的原文是否一致。
- **总 token 用量。** 统计整段对话的实际用量，将生成摘要所需的调用一起计入。
