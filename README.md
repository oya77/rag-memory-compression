# RAG 会话历史压缩

一个用于观察长会话如何压缩的工作台。普通对话和资料提问共用会话入口，可以查看上下文预算、压缩快照并回查原话。左侧会话列表集中管理历史，左侧知识库列表链接到独立的文档管理页。

**FastAPI · Vue 3 · LangChain · SQLite · Qdrant · Mem0**

## 快速开始

准备 Python 3.11 或更新版本、Node.js 20 或更新的长期支持版本，以及阿里云百炼 API Key。默认使用本地 SQLite 和 Qdrant。

### 配置百炼

在仓库根目录执行以下命令，已有配置会保留。

```powershell
if (-not (test-path -literalpath .env)) {
    copy-item -literalpath .env.example -destination .env
}
```

在根目录 `.env` 中填写 `DASHSCOPE_API_KEY`。该文件已被 Git 忽略。进程环境变量优先，其次读取根目录 `.env`，旧版 `backend/.env` 补充缺失项。配置项见 [.env.example](./.env.example)。

### 启动后端

从仓库根目录运行。

```powershell
cd backend
python -m venv .venv
.\.venv\scripts\python.exe -m pip install -r requirements.txt
.\.venv\scripts\python.exe -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

### 启动前端

在另一个终端从仓库根目录运行。

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

默认打开 [工作台](http://127.0.0.1:5173/)，接口说明见 [FastAPI 文档](http://127.0.0.1:8000/docs)。Vite 将 `/api` 代理到本机 8000 端口。后端使用其他地址时，在启动前端前设置进程变量 `RAG_API_ORIGIN`。

## 体验一次历史压缩

1. 从左侧「新建会话」选择一个或多个知识库，再选择完整历史、仅近期、滚动摘要、Mem0 或 LLMLingua-2。首次使用时可在「知识库」管理页先创建一个库，空库也可用于日常聊天。
2. 说「活动代号是蓝杉，预算 300 元」，下一条把预算更正为 180 元，再继续聊几轮。快速体验时，可以在参数设置中将阈值设为 **200 token**、目标设为 **150 token**、优先保留 **1 轮**。
3. 历史超过阈值后再发一条问题，或打开会话顶部的「历史压缩」并点击「立即压缩」。工作台会保存压缩结果和对应的用量。
4. 打开「压缩报告」，对比当轮原文、摘要要点、token 数和节省比例。追问代号及最新预算，并从摘要要点回查更正原话。完整步骤见 [长对话验收](./docs/python会话与知识库功能验收.md#验收长对话记忆)。

## 体验一次资料问答

1. 从左侧「知识库」打开独立管理页，创建知识库并上传 TXT、Markdown 或可提取文本的 PDF。也可以使用仓库的 [星桥借阅规则](./docs/验收样例/星桥借阅规则第一版.txt)。
2. 等文档显示「可问答」后，回到工作台，点「新建会话」并选择本会话可用的知识库。发送闲聊、写作或资料问题时，系统根据当前问题和上下文决定是否检索。需要资料时会统一排序所选知识库的有效片段。
3. 从回答下方打开资料来源。召回片段默认显示文件、位置和短预览，展开条目即可核对原文。问答过程还会显示改写结果、各步耗时和模型用量。
4. 连续问答触发压缩后，打开「压缩详情」，展开记忆要点并跳到支持它的用户或助手原话。手动触发步骤见 [功能验收与样例](./docs/python会话与知识库功能验收.md)。

## 会话历史压缩

默认在会话历史超过 **4,000 token** 时尝试压缩，目标 **2,000 token**，优先保留最近 **4 轮**原文。会话内可以调整参数和切换五种方案。切换后会从完整原话重新准备历史，已保存的报告仍可查看。

| 压缩方式 | 如何使用早期历史 |
| --- | --- |
| 完整历史 | 每轮带入全部原话，手动生成报告记录完整历史用量。 |
| 仅近期 | 每轮保留最近轮次及目标预算内的完整原话，截断结果自动保存报告。 |
| 滚动摘要（默认） | 将移出近期窗口的对话与已有摘要合并，后续使用更新后的摘要和近期原文。 |
| Mem0 | 将早期要点向量化写入独立的 Qdrant 集合，按当前问题检索同一会话的有效要点，并与近期原文一同使用。 |
| LLMLingua-2 | 本地分类器抽取旧历史及已有片段，连续压缩仍指向最初的原话字符位置。本地分类器用量和推理时间单列，模型不可用时记录回退。 |

完整消息始终保存在 SQLite。新生成的记忆要点可追溯到同一会话的原消息。文档换版或移出后，旧回答仍可打开引用时保存的片段。

压缩前后对比按**触发当轮的会话历史**统计。压缩前可查看已有摘要和未覆盖的原话，压缩后可查看新摘要或 Mem0 要点及保留的原话。聊天顶部的累计 LLM token 来自已保存的模型调用用量，分别显示输入、输出和未完整报告的轮次。

## 压缩实验

打开工作台的「压缩实验」，选择黄金集 v1 的蓝杉预算更正样例，或复制当前会话已保存的完整原话。用同一个问题、阈值、目标和近期窗口，对照**完整历史、仅近期原文、滚动摘要、Mem0 和 LLMLingua-2**。完整历史显示将原话全部带入的基线。压缩触发后，其余方法共用相同的近期原话边界。

结果显示真实回答、历史上下文 token、模型调用用量和各方法耗时。点开单组结果可以核对完整回答输入、压缩要点和来源消息。使用冻结样例的原问题时，还能看见代号和现行预算的逐字段评分。实验直接使用共同会话上下文，Mem0 对照使用独立的临时 Qdrant 集合。

### 安装 LLMLingua-2 实验依赖

LLMLingua-2 使用微软发布的多语 BERT 分类器，在本机选择应保留的原文字片段。以下命令在 `backend` 执行，首次下载模型权重约 709 MB。启动服务时使用同一个虚拟环境。 [官方模型和固定版本](https://huggingface.co/microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank/tree/5f0c82792b7ea14c6484e015b6a072009496b7f2)

```powershell
.\.venv\scripts\python.exe -m pip install -r requirements-llmlingua.txt
.\.venv\scripts\hf.exe download microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank config.json tokenizer.json tokenizer_config.json special_tokens_map.json vocab.txt model.safetensors --revision 5f0c82792b7ea14c6484e015b6a072009496b7f2
```

模型权重下载后从本地缓存加载。依赖或权重缺失时，该组结果会说明加载条件，其余组继续运行。

使用 `uv` 创建的虚拟环境也可以运行 `uv pip install --python .\.venv\scripts\python.exe -r requirements-llmlingua.txt` 安装可选依赖。

## 架构与配置

Vue 工作台通过 FastAPI 管理会话和可选知识库，并接收 SSE 问答事件。后端先准备会话上下文。普通会话直接生成回答。进入知识库会话后，系统会判断是否需要查资料，并按需改写追问、检索有效文档版本及生成引用。

### 系统架构

```mermaid
flowchart TD
    accTitle: RAG 工作台系统架构
    accDescr: Vue 工作台通过 FastAPI 管理文档并流式问答。业务记录保存在 SQLite，文档和 Mem0 使用独立的 Qdrant 索引。
    ui["Vue 3 工作台"] <-->|HTTP 与 SSE| api["FastAPI 后端<br/>文档管理与问答编排"]
    api --> db[("SQLite<br/>文档、会话与引用")]
    api --> docs[("文档 Qdrant<br/>片段索引与检索")]
    api --> provider["百炼模型<br/>生成与向量化"]
    api --> history["会话历史压缩<br/>滚动摘要与 Mem0"]
    history --> provider
    history -->|Mem0| memories[("记忆 Qdrant<br/>要点写入与召回")]
    api --> lab["压缩实验<br/>冻结样例或只读会话快照"]
    lab --> provider
    lab --> classifier["本地 LLMLingua-2"]
    lab --> vectors[("实验内存 Qdrant")]
```

[后端路由](./backend/app/router_registry.py) · [文档入库与检索](./backend/app/modules/knowledge/service.py) · [会话持久化](./backend/app/modules/conversation/service.py) · [Mem0 向量存储](./backend/app/ai/memory/long_term/mem0_store.py)

| 默认位置 | 用途 |
| --- | --- |
| `backend/data/app.db` | SQLite，保存文档原件及版本、完整对话、记忆进度、引用快照和问答记录。 |
| `backend/data/qdrant/` | 文档片段向量，集合为 `rag_document_chunks`。 |
| `backend/data/mem0/qdrant/` | Mem0 会话记忆向量，集合为 `rag_conversation_memories`。 |

默认聊天模型为 `qwen-plus`，向量模型为 `text-embedding-v4`（1,024 维）。可以通过 `RAG_CHAT_MODEL`、`RAG_AUXILIARY_MODEL`、`RAG_EMBEDDING_MODEL` 和 `RAG_EMBEDDING_DIMENSIONS` 调整。用 `RAG_DATA_DIR` 指定数据目录，用 `QDRANT_URL` 指定文档索引使用的外部 Qdrant。Mem0 默认使用上表中的本地独立索引。

### 单轮问答与历史压缩

```mermaid
flowchart TD
    accTitle: 单轮问答与会话历史压缩
    accDescr: 按选定的压缩方式及历史 token 阈值准备上下文，再进入普通对话或资料问答，保存成功后发送完成事件。
    ask["读取会话历史并计算 token"] --> method{"会话的压缩方式"}
    method -->|滚动摘要| rolling["超阈值时合并早期原话与摘要<br/>阈值内沿用当前历史"]
    method -->|Mem0| write["超阈值时提炼早期要点<br/>并写入向量库"]
    write --> recall["有有效要点和预算时<br/>按当前问题向量检索"]
    rolling --> scope{"会话范围"}
    recall --> scope
    scope -->|普通会话| reply["以 SSE 流式返回正文"]
    scope -->|知识库会话| route{"需要查资料？"}
    route -->|闲聊| reply
    route -->|资料问答| retrieve["按需改写追问<br/>检索有效文档版本"]
    retrieve -->|引用证据或说明资料不足| reply
    reply --> done["事务保存问答与压缩进度<br/>提交后发送 SSE 完成事件"]
```

组装上下文时，两种方式都保留预算内的近期原话。压缩或召回失败时，本轮使用预算内的历史继续回答，已保存的覆盖进度保持有效。

[滚动摘要](./backend/app/ai/memory/short_term/history.py) · [Mem0 压缩与检索](./backend/app/ai/memory/long_term/compression.py) · [问答编排](./backend/app/ai/agents/chat_agent/service.py)

## 测试与评测

在 `backend` 目录使用快速开始中创建的虚拟环境，安装开发依赖并运行测试与离线金标校验。

```powershell
.\.venv\scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\scripts\python.exe -B -m pytest
.\.venv\scripts\python.exe -B -m scripts.evals validate
```

黄金集 v1 含 **12 条中文虚构会话、30 个检查点**。`replay` 给各对照组相同的标准对话和文档证据，衡量压缩后能否保留关键信息。`e2e` 通过本地 API 走完整问答，记录首段正文耗时、保存完成耗时和模型用量。评测对照包括完整历史 `full`、近期窗口 `recent`、滚动摘要 `rolling` 和 `mem0`。

```powershell
.\.venv\scripts\python.exe -B -m scripts.evals run --mode replay --case budget_changes --repeats 1
.\.venv\scripts\python.exe -B -m scripts.evals run --mode replay --strategy full recent rolling mem0 llmlingua --repeats 3
.\.venv\scripts\python.exe -B -m scripts.evals run --mode e2e --strategy full recent rolling mem0 --repeats 3
```

真实评测会调用百炼。可用 `--case` 限制用例、`--jobs` 调整并发、`--output` 指定应用数据目录之外的新目录。默认输出在系统临时目录的 `githubpro-evals/` 下，其中包含运行清单、逐轮记录和评测报告。

### 4,000／2,000 token 工作台验收

黄金集 v1 使用 `qwen-plus` 和 `text-embedding-v4`，每组跑三遍。阈值 4,000 token，目标 2,000 token，优先保留 4 轮。

| 评测组 | 固定回放 | 真实端到端 | 端到端早期信息 |
| --- | ---: | ---: | ---: |
| 完整历史 | 90/90 | 90/90 | 36/36 |
| 仅近期原文 | 66/90 | 60/90 | 6/36 |
| 滚动摘要 | 90/90 | 90/90 | 36/36 |
| Mem0 | 90/90 | 90/90 | 36/36 |
| LLMLingua-2 | 90/90 | — | — |

蓝杉会话每遍触发 7 次压缩，滚动摘要和 Mem0 的原话审计各通过 12/12。3 个配对长会话中，两种方式的整段 LLM 输入都减少 **67.1%**，计入摘要、分流、改写和回答。真实端到端首段正文耗时中位数分别为滚动摘要普通轮 **0.89 秒**、压缩轮 **2.64 秒**，Mem0 普通轮 **1.35 秒**、压缩轮 **3.77 秒**。

LLMLingua-2 在固定输入回放中通过 90/90，早期信息 36/36。该组生成模型输入为 **70,560 token**，完整历史组为 **303,798 token**。固定回放仅在检查点调用回答模型。该次并发测试包含 39 次本地分类器推理，CPU 推理耗时中位数 **12.91 秒**。

### 6,000／3,000 token 早期对照

使用 `qwen-plus` 与 `text-embedding-v4` 跑完 12 条会话，每组重复三次。下表取自触发阈值 **6,000 token**、压缩目标 **3,000 token**、保留 **4 轮**时的实测。

| 评测组 | 固定回放 | 真实端到端 | 端到端早期信息 |
| --- | ---: | ---: | ---: |
| 完整历史 | 90/90 | 90/90 | 36/36 |
| 仅近期原文 | 66/90 | 60/90 | 6/36 |
| 滚动摘要 | 90/90 | 90/90 | 36/36 |
| Mem0 | 90/90 | 90/90 | 36/36 |

在连续压缩的配对长会话中，**滚动摘要和 Mem0 都比完整历史少用约 59.7% 的 LLM 输入 token**。端到端原话审计两组各通过 12 项。结果适用于本组黄金用例与所列模型配置。

## 文档

- [后端使用说明](./backend/README.md)
- [后端架构与存储](./backend/docs/python后端架构与存储.md)
- [需求与默认参数](./docs/pythonRAG会话记忆压缩需求.md)
- [功能验收与样例](./docs/python会话与知识库功能验收.md)

## 许可证

仓库尚未声明许可证。
