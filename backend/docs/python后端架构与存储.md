# RAG 会话记忆压缩 · 后端架构与存储

**SQLite 记录文档版本、会话和问答结果。Qdrant 保存文档片段的向量，检索范围由 SQLite 的当前版本决定。**

## 模块职责

| 模块 | 职责 |
| --- | --- |
| `app/core` | SQLite 会话与事务、统一响应、异常处理、日志和配置 |
| `app/modules/knowledge` | 知识库、文件上传、索引状态和引用版本状态 |
| `app/modules/conversation` | 会话及消息持久化、同一会话的并发保护 |
| `app/ai/agents/chat_agent` | 组织上下文、对话分流、资料检索、流式回答与保存链路记录 |
| `app/ai/llm` | LangChain 百炼聊天与向量模型适配 |
| `app/ai/memory` | 滚动摘要、Mem0 压缩和长期记忆存储 |
| `app/ai/rag` | 文档解析与切片、Qdrant 适配和回答引用 |
| `migrations` | 既有 SQLite 数据库启动兼容 |

## SQLite 数据

| 表 | 保存内容 |
| --- | --- |
| `knowledge_bases` | 名称、描述和归档状态 |
| `documents` | 知识库归属、当前可检索版本的编号和移出状态 |
| `document_versions` | 版本号、上传原件、文件哈希、解析结果、索引进度和向量模型 |
| `conversations` | 知识库归属、会话标题、压缩方式、归档状态和最近活动时间 |
| `messages` | 完整问题与回答、回答使用的原文引用快照 |
| `conversation_memory` | 当前压缩结果、逐条出处、覆盖消息编号、Mem0 生效条目、压缩前后 token 和累计压缩次数 |
| `qa_runs` | 回答对应的生效参数、改写问题、检索结果、各步耗时和模型用量 |
| `compression_runs` | 手动压缩报告、前后快照和模型用量 |

## 文档入库与版本切换

1. 上传原件并保存待处理版本。TXT、Markdown 与文字版 PDF 按原有结构切分，PDF 不跨页。单片最多 512 token，目标重叠 64 token。
2. 对每个片段逐批向量化，将向量、片段正文和出处写入 Qdrant。Qdrant 使用余弦相似度，并按知识库与版本编号过滤。
3. 向量写入完成后，在 SQLite 中切换当前版本。新版索引失败时，旧版仍可检索。重启后中断的索引标为失败，可手动重试。
4. 移出文档后，后续问答不再召回它的片段。历史回答仍能打开引用快照，并显示「旧版」或「已移出」。

## 会话和问答

普通会话在首次创建时使用现有知识库表中的内部空间，继续沿用会话外键。它在公开接口中返回 `scope: conversation` 和空的 `knowledge_base_id`。知识库会话保留各自的归属、原消息和引用，库与文档管理接口仅处理可见知识库。

历史预算统计当前摘要和未被摘要覆盖的历史消息。估算使用 `cl100k_base`。**默认历史超过 4,000 token 时，向约 2,000 token 压缩，优先保留最近四轮原文。** 每轮的系统指令、检索片段和当前问题另计。

压缩时用已有摘要与新增的早期历史生成下一版摘要，同时参考近期和本轮问题里的条件更正。摘要生成失败时，当轮可使用预算内的近期历史，已保存的覆盖进度继续有效。完整回答、引用、链路记录与新摘要在同一事务中保存。前端收到 `done` 后更新会话状态。

`summary_items` 逐条保存要点和同一会话的来源消息 ID。原话从 `messages` 读取。旧数据库启动时补充缺失列，旧摘要可继续显示覆盖范围。Mem0 使用独立于文档向量库的本地索引。SQLite 保存该会话当前有效的条目标识，召回时按会话与有效标识过滤。重试沿用条目标识，覆盖消息编号随成功回答推进。

成功压缩时，`qa_runs.trace.context.comparison` 留存前后摘要文本、按顺序排列的原话 ID 和各自的 token 计数。工作台从会话消息恢复完整原话。问答完成后可以重新打开会话查看当时的对比。

已提交的自动压缩可以从问答记录读取报告。手动压缩在同一事务保存结果与报告，已满足预算时保存相应说明。会话累计用量覆盖已保存的问答和手动压缩，模型未返回的部分单独标记。

问答先准备会话历史。普通会话直接流式回答。知识库会话按需分流、改写和检索有效文档版本，返回带引用的回答。资料不足时回答可确认的内容并指出缺口。链路记录保存对话分流、所有召回片段及其引用状态，以及摘要、分流与改写、生成回答的模型用量。检索步骤另外记录向量查询的输入 token 估算值。

## HTTP 接口

普通接口统一使用 `/api/v1` 前缀和 `{code, message, data, meta}` 响应结构。运行服务后可在 `/docs` 查看请求参数、响应和全部接口。

| 用途 | 接口 |
| --- | --- |
| 知识库 | `GET/POST /knowledge-bases`、`PATCH /knowledge-bases/{kb_id}` |
| 文档 | `GET/POST /knowledge-bases/{kb_id}/documents`、`GET/DELETE /documents/{id}`、`POST /documents/{id}/replace`、`POST /documents/{id}/retry` |
| 普通会话 | `GET/POST /conversations` |
| 统一会话列表 | `GET /conversations?include_knowledge=true` |
| 知识库会话 | `GET/POST /knowledge-bases/{kb_id}/conversations` |
| 会话详情与管理 | `GET/PATCH /conversations/{id}` |
| 问答 | `POST /conversations/{id}/ask`，返回 SSE |
| 压缩报告 | `POST /conversations/{id}/compress`、`GET /conversations/{id}/compression-reports` |
| 压缩实验 | `POST /memory-experiments/run` |

SSE 先发送 `started`，用 `step` 更新各阶段（`route` 标识为 `chat` 或 `knowledge`），用 `delta` 发送正文，最后用 `done` 返回保存后的消息和记忆状态。如果生成或保存失败，返回 `error`。
