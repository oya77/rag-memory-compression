# RAG 会话记忆压缩 · 后端架构与存储

**SQLite 记录文档版本、会话和问答结果。Qdrant 保存文档片段的向量，检索范围由 SQLite 的当前版本决定。**

## 模块职责

| 模块 | 职责 |
| --- | --- |
| `app/core` | SQLite 会话与事务、统一响应、异常处理、日志和配置 |
| `app/modules/knowledge` | 知识库、文件上传、解析切片、索引状态和引用版本状态 |
| `app/modules/conversation` | 会话及消息持久化、滚动摘要、同一会话的并发保护 |
| `app/qa` | 组织上下文、改写追问、检索、流式回答与保存链路记录 |
| `app/integrations` | LangChain 百炼模型适配器、Qdrant 适配器 |

## SQLite 数据

| 表 | 保存内容 |
| --- | --- |
| `knowledge_bases` | 名称、描述和归档状态 |
| `documents` | 知识库归属、当前可检索版本的编号和移出状态 |
| `document_versions` | 版本号、上传原件、文件哈希、解析结果、索引进度和向量模型 |
| `conversations` | 知识库归属、会话标题、归档状态和最近活动时间 |
| `messages` | 完整问题与回答、回答使用的原文引用快照 |
| `conversation_memory` | 当前滚动摘要、覆盖消息编号、压缩前后 token 和累计压缩次数 |
| `qa_runs` | 回答对应的生效参数、改写问题、检索结果、各步耗时和模型用量 |

## 文档入库与版本切换

1. 上传原件并保存待处理版本。TXT、Markdown 与文字版 PDF 按原有结构切分，PDF 不跨页。单片最多 512 token，目标重叠 64 token。
2. 对每个片段逐批向量化，将向量、片段正文和出处写入 Qdrant。Qdrant 使用余弦相似度，并按知识库与版本编号过滤。
3. 向量写入完成后，在 SQLite 中切换当前版本。新版索引失败时，旧版仍可检索。重启后中断的索引标为失败，可手动重试。
4. 移出文档后，后续问答不再召回它的片段。历史回答仍能打开引用快照，并显示「旧版」或「已移出」。

## 会话和问答

历史预算统计当前摘要和未被摘要覆盖的历史消息。估算使用 `cl100k_base`。**默认历史超过 6,000 token 时，向约 3,000 token 压缩，优先保留最近四轮原文。** 每轮的系统指令、检索片段和当前问题另计。

压缩时用已有摘要与新增的早期历史生成下一版摘要，同时参考近期和本轮问题里的条件更正。摘要生成失败时，当轮可使用预算内的近期历史，已保存的覆盖进度继续有效。完整回答、引用、链路记录与新摘要在同一事务中保存。前端收到 `done` 后更新会话状态。

问答依次准备历史、按需改写追问、检索文档、生成带引用的回答。资料不足时回答可确认的内容并指出缺口。链路记录保存摘要、改写和回答的模型用量，检索步骤另外记录向量查询的输入 token 估算值。

## HTTP 接口

普通接口统一使用 `/api/v1` 前缀和 `{code, message, data, meta}` 响应结构。运行服务后可在 `/docs` 查看请求参数、响应和全部接口。

| 用途 | 接口 |
| --- | --- |
| 知识库 | `GET/POST /knowledge-bases`、`PATCH /knowledge-bases/{kb_id}` |
| 文档 | `GET/POST /knowledge-bases/{kb_id}/documents`、`GET/DELETE /documents/{id}`、`POST /documents/{id}/replace`、`POST /documents/{id}/retry` |
| 会话 | `GET/POST /knowledge-bases/{kb_id}/conversations`、`GET/PATCH /conversations/{id}` |
| 问答 | `POST /conversations/{id}/ask`，返回 SSE |

SSE 先发送 `started`，用 `step` 更新各阶段、`delta` 发送正文，最后用 `done` 返回保存后的消息和记忆状态。如果生成或保存失败，返回 `error`。
