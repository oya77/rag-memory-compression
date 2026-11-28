# RAG Conversation History Compression

**A local RAG workbench for comparing conversation history strategies, inspecting compression, and tracing memories back to their original messages**

[简体中文](./README.md) · **English**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Vue 3](https://img.shields.io/badge/Vue-3-42B883?style=flat-square&logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangChain](https://img.shields.io/badge/LangChain-1C3C3C?style=flat-square&logo=langchain&logoColor=white)](https://www.langchain.com/)
[![Qdrant](https://img.shields.io/badge/Qdrant-EA4267?style=flat-square)](https://qdrant.tech/)

[Demo](#demo) · [Quick start](#quick-start) · [Testing and evaluation](#testing-and-evaluation) · [Roadmap](#roadmap)

---

## Overview

Chat and ask questions about documents in the same workbench, then see how history compression affects later answers. **SQLite stores the complete conversation. Compression reports let you compare the original messages with the history sent to the model.**

- **Five history strategies.** Switch between full history, recent turns, rolling summaries, Mem0, and LLMLingua-2. Inspect the history token counts before and after compression, the retained context, and each memory's source.
- **Question answering across knowledge bases.** Upload TXT, Markdown, and text-based PDFs. The workbench rewrites follow-up questions as needed, combines BM25 and vector retrieval, deduplicates and reranks candidates, and streams answers over SSE.
- **Document versions and citations.** Upload or replace documents and retry indexing. After a document changes, older answers still link to the passages they originally cited.
- **Compression experiments.** Run all five strategies against the same conversation and question, then compare answers, historical context, model usage, and latency.

## Demo

[![A library answer gives a limit of three books for 21 days and shows the cited borrowing rule](./docs/assets/rag-qa.png)](./docs/assets/rag-qa.png)

*Figure 1. Knowledge-base question answering with the cited passage open.*

[![A rolling summary report shows the context and history token counts before and after compression](./docs/assets/history-compression.png)](./docs/assets/history-compression.png)

*Figure 2. Rolling summary comparison. Estimated historical context falls from 248 to 87 tokens.*

The Xingqiao example verifies a borrowing limit of **3 books** for **21 days**. The Blue Cedar example uses a **200-token** trigger, a **150-token** target, and a preference to retain the latest **1 turn**. After compression, a follow-up answer gives the updated budget of **180 CNY**, and the summary links to the original correction in turn 2. [Xingqiao borrowing rules](./docs/验收样例/星桥借阅规则第一版.txt) · [Compression walkthrough](./docs/python会话与知识库功能验收.md#验收长对话记忆)

## Architecture

### System layers

[![RAG workbench layers for use cases, product features, Vue and FastAPI, core processing, storage, and models](./docs/assets/system-architecture.png)](./docs/assets/system-architecture.png)

Vue 3 provides the workbench, knowledge-base management, and compression experiments. FastAPI handles HTTP requests and streams events over SSE. SQLite stores conversations, document versions, and citation snapshots. Qdrant holds separate document and Mem0 indexes. Alibaba Cloud Model Studio supplies hosted models, and LLMLingua-2 can run local extractive compression.

### Single-turn Q&A and memory flow

[![A question and its conversation context enter from the left. Direct chat and knowledge-base retrieval form two branches before streaming and saving the answer](./docs/assets/qa-memory-flow.png)](./docs/assets/qa-memory-flow.png)

The backend prepares conversation context first. When retrieval is needed, it rewrites the question as needed, runs hybrid retrieval, and reranks the results. Both paths stream the answer, check citations when evidence is present, and save the turn and its memory state before sending the completion event.

| Module | Responsibility |
| --- | --- |
| `frontend/` | Chat workbench, knowledge bases, compression reports, and experiments |
| `backend/app/modules/` | Knowledge-base and conversation APIs, document versions, and Q&A records |
| `backend/app/ai/` | Q&A orchestration, retrieval, citations, history strategies, and model adapters |
| `backend/app/core/` | Configuration, database access, logging, and HTTP infrastructure |
| `backend/scripts/evals/` | Fixed replay, end-to-end evaluation, and report export |

[Backend guide](./backend/README.md) · [Backend architecture and storage](./backend/docs/python后端架构与存储.md)

## Quick start

Use **Python 3.11 or later** and **Node.js 22 or 24**. Answer generation and embedding require a Model Studio API key. [Alibaba Cloud Model Studio](https://bailian.console.aliyun.com/)

### 1. Install dependencies

Open PowerShell in the repository root.

```powershell
cd backend
python -m venv .venv
.\.venv\scripts\python.exe -m pip install -r requirements.txt
cd ..\frontend
npm.cmd ci
cd ..
```

### 2. Configure Model Studio

Create a local configuration from the repository root, then set `DASHSCOPE_API_KEY` in `.env`.

```powershell
if (-not (test-path -literalpath .env)) {
    copy-item -literalpath .env.example -destination .env
}
```

### 3. Start the backend and frontend

Run the commands in separate terminals, each starting at the repository root.

```powershell
# terminal 1: start the backend
cd backend
.\.venv\scripts\python.exe -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

```powershell
# terminal 2: start the frontend
cd frontend
npm.cmd run dev -- --host 127.0.0.1
```

[Open the workbench](http://127.0.0.1:5173/) · [API docs](http://127.0.0.1:8000/docs) · [Backend health check](http://127.0.0.1:8000/api/v1/health)

### 4. Try the workbench

1. Open knowledge-base management from the sidebar. Create a knowledge base, upload a sample document, and wait for it to become available for Q&A.
2. Return to the workbench and start a new conversation. Select the knowledge bases and the history strategy. Ask a question and open the sources below the answer to inspect its evidence.
3. Open the history-compression panel for token usage or the compression report for a before-and-after comparison. The compression experiments panel also offers a built-in East Branch reading-space example for comparing all five strategies.

[Walkthrough and sample files](./docs/python会话与知识库功能验收.md)

## Configuration

Environment variables are read from the process environment, the repository root `.env`, and the compatibility file `backend/.env`, in that order. [.env.example](./.env.example)

| Setting | Default | Purpose |
| --- | --- | --- |
| `DASHSCOPE_API_KEY` | Required | Model Studio API key |
| `RAG_CHAT_MODEL` / `RAG_AUXILIARY_MODEL` | `qwen-plus` / same as the chat model | Chat and auxiliary models |
| `RAG_EMBEDDING_MODEL` / `RAG_EMBEDDING_DIMENSIONS` | `text-embedding-v4` / `1024` | Embedding model and dimensions for documents and memories |
| `RAG_DATA_DIR` | `backend/data/` | SQLite, the document index, and the separate Mem0 index |
| `QDRANT_URL` | Local document index | External Qdrant endpoint for document vectors when set |
| `RAG_API_ORIGIN` | `http://127.0.0.1:8000` | Vite's `/api` proxy target, set before starting the frontend |

**Rolling summary** is the default. The workbench attempts compression when history exceeds **4,000 tokens**, targets **2,000 tokens**, and prioritizes keeping the latest **4 turns** verbatim. Knowledge-base Q&A uses up to **3 evidence chunks** after fusion and reranking by default. You can change these values in the conversation settings. [Initial requirements and parameter ranges](./docs/pythonRAG会话记忆压缩需求.md)

| History strategy | Context sent to the model |
| --- | --- |
| Full history | Every original message, used as the comparison baseline. |
| Recent turns | Verbatim messages from the recent window, within the target budget. |
| Rolling summary | A cumulative summary of earlier turns and the recent original messages. |
| Mem0 | Relevant active memories retrieved from the same conversation, followed by the recent original messages. |
| LLMLingua-2 | Extracted spans from earlier history and the recent original messages, with references to the original spans. |

### Optional LLMLingua-2 dependencies

Run these commands in `backend`. The initial model download is about 709 MB.

```powershell
.\.venv\scripts\python.exe -m pip install -r requirements-llmlingua.txt
.\.venv\scripts\hf.exe download microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank config.json tokenizer.json tokenizer_config.json special_tokens_map.json vocab.txt model.safetensors --revision 5f0c82792b7ea14c6484e015b6a072009496b7f2
```

[LLMLingua-2 model and pinned revision](https://huggingface.co/microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank/tree/5f0c82792b7ea14c6484e015b6a072009496b7f2)

## FAQ

<details>
<summary><b>Why are there no sources after uploading a document?</b></summary>

Check whether the document is available for Q&A and whether the current conversation is linked to its knowledge base. The workbench answers casual chat and writing requests directly. When you want to check a source, name the document or knowledge base in your question.

</details>

<details>
<summary><b>Why does the workbench open but fail to generate an answer?</b></summary>

Check `data.provider_configured` in the backend health response. If the service has loaded a key, check that the Model Studio credentials are valid and that the backend can reach the model API. The backend port used by the frontend should match `RAG_API_ORIGIN`. [Backend health check](http://127.0.0.1:8000/api/v1/health)

</details>

<details>
<summary><b>Why did LLMLingua-2 fall back?</b></summary>

Check that the virtual environment running the backend has the optional dependencies and that the pinned model is in the current user's cache. The compression report or experiment results contain the error details.

</details>

## Testing and evaluation

Install the development dependencies, run the tests, and validate the evaluation dataset offline from the `backend` directory.

```powershell
.\.venv\scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\scripts\python.exe -B -m pytest
.\.venv\scripts\python.exe -B -m scripts.evals validate
```

The Shanghai Library reader-services dataset contains **10 documents, 12 conversations, and 30 checkpoints**. The `replay` mode compares history strategies using the same reference conversations and annotated evidence. The `e2e` mode exercises the API, indexing, retrieval, and citation pipeline. Both modes call Model Studio. By default, run manifests, per-turn records, and reports go to `githubpro-evals/` under the system temporary directory.

```powershell
.\.venv\scripts\python.exe -B -m scripts.evals run --mode replay --case research_visit --strategy full rolling --repeats 1
.\.venv\scripts\python.exe -B -m scripts.evals run --mode e2e --strategy full --repeats 1 --jobs 4
```

[Scenarios, reference answers, and hybrid retrieval results](./docs/上海图书馆读者服务咨询场景.md)

## Roadmap

- **Improve multi-turn RAG.** Resolve references and omitted details in follow-up questions. Split questions with several conditions into separately searchable subquestions. Check retrieval and citations for each condition in questions that combine a return deadline with an overdue fee.
- **Improve conversation memory compression.** Try topic-based summaries and dynamic context budgets. Prioritize constraints, numbers, and recent corrections. Compare all five strategies on the same corpus and model using information retention, token usage, and time to first answer text.
- **Add entity-graph memory.** Extract entities, relationships, and key facts from conversations and link each fact to its source message. Keep previous versions when a fact is corrected, and retrieve relevant facts through entity relationships within the same conversation.
- **Add Ragas evaluation.** Use the existing corpus to measure answer faithfulness and context precision and recall. Report these metrics alongside the existing routing and citation checks. [Ragas metrics](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)
- **Add Milvus as a vector-store option.** Compare Milvus and Qdrant on retrieval recall, query latency, and index resource usage using the same corpus, embedding model, and retrieval count. [Milvus documentation](https://milvus.io/docs/overview.md)
- **Introduce Redis caching.** Cache reusable query embeddings and retrieval candidates. Scope candidate caches to the knowledge base and its active document versions, and set an expiration. Measure the effect with cache hit rates and per-stage timings. [Redis key expiration](https://redis.io/docs/latest/commands/expire/)
- **Expand conversation and document regression coverage.** Verify that older citations open after a document version changes and that original messages and historical citations remain accessible after every linked knowledge base is deleted.

## License

The project's original source code is licensed under the [MIT License](./LICENSE). Third-party materials and excerpts in the evaluation dataset are subject to their source terms or permission from the relevant rights holders. [Dataset sources and permissions](./docs/上海图书馆读者服务咨询场景.md#资料来源与授权范围)

## Acknowledgments

Models and memory components used in this project include [Alibaba Cloud Model Studio and Qwen](https://bailian.console.aliyun.com/), [Mem0](https://github.com/mem0ai/mem0), and [Microsoft LLMLingua](https://github.com/microsoft/LLMLingua).
