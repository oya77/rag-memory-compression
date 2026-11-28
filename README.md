# RAG 会话历史压缩

**对照长会话历史策略、核对压缩效果和回查原话的本地 RAG 工作台**

**简体中文** · [English](./README.en.md)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Vue 3](https://img.shields.io/badge/Vue-3-42B883?style=flat-square&logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangChain](https://img.shields.io/badge/LangChain-1C3C3C?style=flat-square&logo=langchain&logoColor=white)](https://www.langchain.com/)
[![Qdrant](https://img.shields.io/badge/Qdrant-EA4267?style=flat-square)](https://qdrant.tech/)

[效果展示](#效果展示) · [快速开始](#快速开始) · [测试与评测](#测试与评测) · [后续优化方向](#后续优化方向)

---

## 项目简介

在同一个工作台进行日常对话和知识库问答，并观察历史压缩对后续回答的影响。**完整对话保存在 SQLite，压缩报告可以对照原话和实际带入模型的历史。**

- **五种会话历史策略**。在完整历史、仅近期、滚动摘要、Mem0 和 LLMLingua-2 之间切换，查看压缩前后的历史 token、保留内容和记忆出处。
- **多知识库问答**。支持 TXT、Markdown 和可提取文本的 PDF。按需改写追问，以 BM25 与向量混合召回、融合去重和模型精排定位证据，通过 SSE 流式回答。
- **文档版本与引用**。支持文档上传、替换和索引重试。文档更新后，旧回答仍可打开当时引用的片段。
- **压缩实验**。使用同一段历史和同一个问题对照五种策略，检查回答、历史上下文、模型用量和处理耗时。

## 效果展示

[![星桥借阅问答给出 3 册、21 天，右侧展示引用的借阅规则](./docs/assets/rag-qa.png)](./docs/assets/rag-qa.png)

*图 1 · 知识库问答与原文引用*

[![滚动摘要报告并排展示压缩前后的上下文及 token 数](./docs/assets/history-compression.png)](./docs/assets/history-compression.png)

*图 2 · 滚动摘要前后对比，历史上下文估算从 248 降至 87 token*

星桥示例核对了普通图书的借阅上限 **3 册**和期限 **21 天**。蓝杉示例采用 **200 token** 触发阈值、**150 token** 压缩目标，优先保留最近 **1 轮**。压缩后续聊答出最新预算 **180 元**，摘要可回查第 2 轮的更正原话。[星桥借阅规则](./docs/验收样例/星桥借阅规则第一版.txt) · [压缩验收步骤](./docs/python会话与知识库功能验收.md#验收长对话记忆)

## 技术架构

### 系统分层架构

[![RAG 工作台分层架构，包括使用场景、工作台功能、Vue 与 FastAPI 的交互、核心处理和存储模型](./docs/assets/system-architecture.png)](./docs/assets/system-architecture.png)

### 单轮问答与记忆流程

[![单轮问答与记忆流程，从左侧问题和会话上下文出发，经跳过检索或知识库检索两条分支，汇合到流式回答与结果保存](./docs/assets/qa-memory-flow.png)](./docs/assets/qa-memory-flow.png)

| 模块 | 职责 |
| --- | --- |
| `frontend/` | 对话工作台、知识库管理、压缩报告和实验 |
| `backend/app/modules/` | 知识库与会话接口、文档版本和问答记录 |
| `backend/app/ai/` | 问答编排、检索、引用、记忆策略和模型适配 |
| `backend/app/core/` | 配置、数据库、日志和 HTTP 基础设施 |
| `backend/scripts/evals/` | 固定回放、端到端评测和报告导出 |

[后端使用说明](./backend/README.md) · [后端架构与存储](./backend/docs/python后端架构与存储.md)

## 快速开始

推荐使用 **Python 3.11 或更新版本、Node.js 22 或 24**。生成回答和向量需要百炼 API Key。[阿里云百炼](https://bailian.console.aliyun.com/)

### 1. 安装依赖

在仓库根目录打开 PowerShell。

```powershell
cd backend
python -m venv .venv
.\.venv\scripts\python.exe -m pip install -r requirements.txt
cd ..\frontend
npm.cmd ci
cd ..
```

### 2. 配置百炼

从仓库根目录创建本地配置，再在 `.env` 中填写 `DASHSCOPE_API_KEY`。

```powershell
if (-not (test-path -literalpath .env)) {
    copy-item -literalpath .env.example -destination .env
}
```

### 3. 启动前后端

两个终端分别从仓库根目录运行下面的命令。

```powershell
# 终端 1：启动后端
cd backend
.\.venv\scripts\python.exe -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

```powershell
# 终端 2：启动前端
cd frontend
npm.cmd run dev -- --host 127.0.0.1
```

[打开工作台](http://127.0.0.1:5173/) · [API 文档](http://127.0.0.1:8000/docs) · [后端健康检查](http://127.0.0.1:8000/api/v1/health)

### 4. 使用流程

1. 从左侧知识库打开「管理」，新建知识库，上传验收样例并等待文档显示「可问答」。
2. 回到工作台，点「新建会话」，选择要查询的知识库和压缩方式。提问后，从回答下方打开「资料来源」核对证据。
3. 打开「历史压缩」查看用量，或进入「压缩报告」核对前后对比。也可以打开「压缩实验」，直接使用东馆阅读空间走访样例对照五种策略。

[功能验收与样例](./docs/python会话与知识库功能验收.md)

## 配置说明

环境变量的优先级依次为进程环境、仓库根目录 `.env` 和后端兼容配置 `backend/.env`。完整配置见 [.env.example](./.env.example)。

| 配置项 | 默认值 | 作用 |
| --- | --- | --- |
| `DASHSCOPE_API_KEY` | 需填写 | 百炼模型调用凭据 |
| `RAG_CHAT_MODEL` / `RAG_AUXILIARY_MODEL` | `qwen-plus` / 跟随聊天模型 | 回答模型和辅助模型 |
| `RAG_EMBEDDING_MODEL` / `RAG_EMBEDDING_DIMENSIONS` | `text-embedding-v4` / `1024` | 文档与记忆的向量模型和维度 |
| `RAG_DATA_DIR` | `backend/data/` | SQLite、文档索引和独立的 Mem0 索引 |
| `QDRANT_URL` | 本地文档索引 | 设置后使用外部 Qdrant 存储文档向量 |
| `RAG_API_ORIGIN` | `http://127.0.0.1:8000` | Vite 的 `/api` 代理目标，在前端启动前设置 |

默认使用**滚动摘要**，历史超过 **4,000 token** 时尝试压缩，目标 **2,000 token**，优先保留最近 **4 轮**原话。知识库问答默认取融合与精排后的最多 **3 个证据片段**。可在「会话参数」中调整。[首版需求与参数范围](./docs/pythonRAG会话记忆压缩需求.md)

| 历史策略 | 传给模型的会话历史 |
| --- | --- |
| 完整历史 | 全部原话，作为对照基线。 |
| 仅近期 | 近期窗口和目标预算内的完整原话。 |
| 滚动摘要 | 早期对话的累计摘要与近期原话。 |
| Mem0 | 按当前问题召回同一会话的有效记忆要点，再加入近期原话。 |
| LLMLingua-2 | 本地分类器提取的旧历史片段与近期原话，保留片段对应的原话位置。 |

### 可选的 LLMLingua-2 依赖

在 `backend` 目录执行。模型首次下载约 709 MB。

```powershell
.\.venv\scripts\python.exe -m pip install -r requirements-llmlingua.txt
.\.venv\scripts\hf.exe download microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank config.json tokenizer.json tokenizer_config.json special_tokens_map.json vocab.txt model.safetensors --revision 5f0c82792b7ea14c6484e015b6a072009496b7f2
```

[LLMLingua-2 模型与固定版本](https://huggingface.co/microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank/tree/5f0c82792b7ea14c6484e015b6a072009496b7f2)

## 常见问题

<details>
<summary><b>上传文档后，为什么没有资料来源？</b></summary>

先确认文档显示「可问答」，并检查当前会话是否选择了该文档所属的知识库。闲聊和写作会按意图直接回答。核对资料时可以在问题中点明文档或知识库。

</details>

<details>
<summary><b>工作台能打开，为什么无法生成回答？</b></summary>

先查看健康检查返回的 `data.provider_configured`。如果已读取密钥，再检查百炼凭据是否有效及后端是否能连接模型服务。前端访问的后端端口应与 `RAG_API_ORIGIN` 一致。[后端健康检查](http://127.0.0.1:8000/api/v1/health)

</details>

<details>
<summary><b>为什么 LLMLingua-2 显示回退？</b></summary>

检查启动后端所用的虚拟环境是否已安装可选依赖，固定版本的模型是否已下载到当前用户的缓存。查看压缩报告或实验结果中的错误提示。

</details>

## 测试与评测

在 `backend` 目录安装开发依赖，执行测试与离线金标校验。

```powershell
.\.venv\scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\scripts\python.exe -B -m pytest
.\.venv\scripts\python.exe -B -m scripts.evals validate
```

上海图书馆读者服务语料包含 **10 篇资料、12 段咨询对话和 30 个检查点**。`replay` 在相同的参考对话与标注证据下比较历史策略，`e2e` 走实际 API、索引、召回和引用。两种模式都会调用百炼，默认把运行清单、逐轮记录及报告写到系统临时目录的 `githubpro-evals/`。

```powershell
.\.venv\scripts\python.exe -B -m scripts.evals run --mode replay --case research_visit --strategy full rolling --repeats 1
.\.venv\scripts\python.exe -B -m scripts.evals run --mode e2e --strategy full --repeats 1 --jobs 4
```

[咨询场景、参考答案与混合检索实测结果](./docs/上海图书馆读者服务咨询场景.md)

## 后续优化方向

- **增强多轮 RAG。** 改进含指代和省略的追问改写，将多条件问题拆成可独立检索的子问题。对归还期限和逾期费用这类组合问题，逐项核对证据召回与引用。
- **增强会话记忆压缩。** 试验按话题分段摘要和动态分配上下文预算，优先保留关键约束、数字和最新更正。用同一语料和模型对照五种历史策略，比较关键信息保留率、token 用量及首段正文耗时。
- **增加实体图记忆。** 从会话中提取实体、关系和关键事实，每条事实关联原消息。发生更正时更新当前有效事实并保留历史版本，追问时按实体关系召回同一会话的相关记忆。
- **引入 RAGAS 评测。** 使用现有咨询语料评估回答忠实度、上下文精确率和召回率，与已有的分流和引用检查一同报告。[RAGAS 评测指标](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)
- **接入 Milvus 向量库。** 将 Milvus 加入文档向量存储的备选方案，用相同语料、向量模型和召回数量对比 Qdrant 与 Milvus 的召回率、查询延迟和索引资源占用。[Milvus 文档](https://milvus.io/docs/overview.md)
- **引入 Redis 缓存。** 缓存可复用的查询向量和检索候选，按知识库和有效文档版本隔离候选缓存并设置过期时间。用缓存命中率和各阶段耗时验证收益。[Redis 键过期机制](https://redis.io/docs/latest/commands/expire/)
- **补齐会话和文档的回归用例。** 核对文档换版后旧引用仍能打开，以及关联知识库全部删除后会话仍可查看原话和历史引用。

## 许可证

本项目原创代码采用 [MIT 许可证](./LICENSE)。评测语料中的第三方资料及引文按原始来源条款或权利人授权使用。[资料来源与授权范围](./docs/上海图书馆读者服务咨询场景.md#资料来源与授权范围)

## 致谢

感谢本项目使用的模型与记忆组件。[阿里云百炼与 Qwen](https://bailian.console.aliyun.com/) · [Mem0](https://github.com/mem0ai/mem0) · [Microsoft LLMLingua](https://github.com/microsoft/LLMLingua)
