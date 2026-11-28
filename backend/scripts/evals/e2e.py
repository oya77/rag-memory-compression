"""通过实际 SSE 接口评测问答、持久化和文档版本。"""

import asyncio
import json
import os
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from time import perf_counter

import httpx

from .dataset import Case, Document, Golden, Turn
from .provenance import answer_checks, audit_answer, audit_reload, original_view, reload_check
from .replay import ms, unknown_usage
from .scoring import score

root = "/api/v1"


class Server:
    def __init__(self, data: Path, strategy: str):
        self.data = data.resolve()
        self.strategy = strategy
        self.generation = 0
        self.process = None
        self.client = None

    async def open(self) -> httpx.AsyncClient:
        self.data.mkdir(parents=True, exist_ok=True)
        self.generation += 1
        ready = self.data / f"ready-{self.generation}.json"
        self.stop = self.data / f"stop-{self.generation}"
        database = (self.data / "app.db").as_posix()
        env = {
            **os.environ,
            "RAG_DATA_DIR": str(self.data),
            "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
            "LOG_DIR": str(self.data / "logs"),
            "QDRANT_URL": "",
            "QDRANT_API_KEY": "",
            "PYTHONUTF8": "1",
        }
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with (self.data / f"server-{self.generation}.log").open("wb") as log:
            self.process = await asyncio.create_subprocess_exec(
                sys.executable, "-B", "-m", "scripts.evals.server", self.strategy, str(ready), str(self.stop),
                env=env, stdout=log, stderr=log, creationflags=flags,
            )
        for _ in range(300):
            if ready.is_file():
                try:
                    port = json.loads(ready.read_text(encoding="utf-8"))["port"]
                except (OSError, ValueError, KeyError):
                    await asyncio.sleep(0.1)
                    continue
                self.client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=130, trust_env=False)
                return self.client
            if self.process.returncode is not None:
                break
            await asyncio.sleep(0.1)
        raise RuntimeError(f"本地评测后端启动失败，详见 {self.data} 下的日志")

    async def close(self) -> None:
        if self.client:
            await self.client.aclose()
            self.client = None
        if self.process and self.process.returncode is None:
            self.stop.touch()
            try:
                await asyncio.wait_for(self.process.wait(), 10)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    self.process.kill()
                await self.process.wait()
        self.process = None

    async def restart(self) -> httpx.AsyncClient:
        await self.close()
        return await self.open()


async def _request(client: httpx.AsyncClient, method: str, path: str, **kwargs):
    response = await client.request(method, root + path, **kwargs)
    payload = response.json()
    if response.is_error or payload.get("code", 0) >= 400:
        raise RuntimeError(payload.get("message") or f"HTTP {response.status_code}")
    return payload["data"]


async def _wait_index(client: httpx.AsyncClient, kb_id: int, document_id: int, version: int) -> None:
    started = perf_counter()
    while perf_counter() - started < 120:
        documents = await _request(client, "GET", f"/knowledge-bases/{kb_id}/documents")
        doc = next((document for document in documents if document["id"] == document_id), None)
        if doc and doc["latest_version"]["id"] == version:
            latest = doc["latest_version"]
            if latest["status"] == "ready":
                return
            if latest["status"] == "failed":
                raise RuntimeError(latest.get("error_message") or "评测资料索引失败")
        await asyncio.sleep(0.2)
    raise RuntimeError("评测资料索引超时")


def _file(doc: Document) -> tuple:
    return (doc.file, doc.text.encode("utf-8"), "text/plain")


async def _index(client: httpx.AsyncClient, kb_id: int, golden: Golden, keys: list[str]) -> dict[str, int]:
    result = await _request(client, "POST", f"/knowledge-bases/{kb_id}/documents",
                            files=[("files", _file(golden.documents[key])) for key in keys])
    docs = {doc["filename"]: doc for doc in result["items"]}
    ids = {}
    for key in keys:
        doc = docs[golden.documents[key].file]
        ids[key] = doc["id"]
        await _wait_index(client, kb_id, doc["id"], doc["latest_version"]["id"])
    return ids


async def _events(response: httpx.Response):
    name = "message"
    data = []
    async for line in response.aiter_lines():
        if not line:
            if data:
                yield name, json.loads("\n".join(data))
            name, data = "message", []
        else:
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                name = value or "message"
            elif field == "data":
                data.append(value)


async def _ask(client: httpx.AsyncClient, conversation_id: int, text: str) -> dict:
    started = perf_counter()
    ttft = None
    steps = {}
    try:
        async with client.stream("POST", root + f"/conversations/{conversation_id}/ask",
                                 json={"question": text}, headers={"Accept": "text/event-stream"}) as response:
            if response.is_error:
                await response.aread()
                raise RuntimeError(response.json().get("message") or f"HTTP {response.status_code}")
            async for event, payload in _events(response):
                if event == "step":
                    steps[payload["step"]] = payload
                elif event == "delta" and ttft is None and payload.get("text"):
                    ttft = ms(started)
                elif event == "error":
                    raise RuntimeError(payload["message"])
                elif event == "done":
                    if ttft is None:
                        raise RuntimeError("完成事件前缺少正文")
                    return _completed(payload, ttft, ms(started))
        raise RuntimeError("流式问答未返回完成事件")
    except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as exc:
        return {"status": "error", "error": str(exc) or type(exc).__name__, "ttft_ms": ttft,
                "elapsed_ms": ms(started), "context_status": steps.get("context", {}).get("compression_status"),
                "summary_usage": unknown_usage, "route_usage": unknown_usage, "answer_usage": unknown_usage}


def _completed(done: dict, ttft: float, elapsed: float) -> dict:
    message = done["message"]
    run = message["run"]
    trace, tokens = run["trace"], run["tokens"]
    context = trace.get("context", {})
    retrieval = trace.get("retrieve", {})
    return {
        "status": "done", "answer": message["content"], "citations": message["citations"],
        "route": trace.get("route", {}).get("route"), "rewritten_question": run["rewritten_question"],
        "context_status": context.get("status"), "context_trace": context,
        "history_tokens_estimate": context.get("after_tokens"),
        "summary_usage": tokens.get("summary", unknown_usage), "route_usage": tokens.get("route", unknown_usage),
        "rerank_usage": tokens.get("rerank", {"input_tokens": 0, "output_tokens": 0}),
        "answer_usage": tokens.get("answer", unknown_usage), "memory_usage": context.get("mem0"),
        "embedding_input_tokens_estimate": retrieval.get("embedding_input_tokens_estimate"),
        "retrieval": retrieval, "ttft_ms": ttft, "elapsed_ms": elapsed, "server_ms": done.get("complete_ms"),
        "_memory": done.get("memory"),
        "_saved_messages": [done["user_message"], message],
    }


def _row(case: Case, strategy: str, trial: int, index: int, turn: Turn, control: bool) -> dict:
    return {
        "mode": "e2e", "case": case.id, "strategy": strategy, "trial": trial, "turn": index, "control": control,
        "check": turn.check.id if turn.check else None, "expected_route": turn.check.route if turn.check else None,
        "question": turn.user, "reference_answer": turn.assistant,
        "early": bool(turn.check and turn.check.early), "critical": bool(turn.check and turn.check.critical),
    }


async def _conversation(
    server: Server, client: httpx.AsyncClient, kb_id: int, doc_ids: dict[str, int], golden: Golden,
    case: Case, turns: list[Turn], strategy: str, trial: int, emit, *, control: bool = False,
) -> None:
    prior_error = None
    saved = 0
    audit = case.id == "budget_changes" and strategy in ("rolling", "mem0") and not control
    originals = []
    persisted_memory = None
    try:
        conversation = await _request(client, "POST", f"/knowledge-bases/{kb_id}/conversations",
                                      json={"compression_method": strategy})
        conversation_id = conversation["id"]
    except Exception as exc:
        prior_error = str(exc) or type(exc).__name__
    for index, turn in enumerate(turns, 1):
        row = _row(case, strategy, trial, index, turn, control)
        if prior_error:
            emit({**row, "status": "error", "error": prior_error})
            continue
        try:
            if turn.restart_before:
                client = await server.restart()
                reopened = await _request(client, "GET", f"/conversations/{conversation_id}")
                if audit and row["check"] == reload_check:
                    row["provenance_reload"] = audit_reload(
                        persisted_memory, reopened.get("memory"), originals, reopened["messages"],
                    )
                if len(reopened["messages"]) != saved:
                    raise RuntimeError("服务重开后会话原文数量不一致")
                row["resumed_messages"] = len(reopened["messages"])
            if swap := turn.replace_before:
                document_id = doc_ids.pop(swap.previous)
                doc = await _request(client, "POST", f"/documents/{document_id}/replace",
                                     files={"file": _file(golden.documents[swap.current])})
                doc_ids[swap.current] = document_id
                await _wait_index(client, kb_id, document_id, doc["latest_version"]["id"])
            result = await _ask(client, conversation_id, turn.user)
        except Exception as exc:
            prior_error = str(exc) or type(exc).__name__
            result = {"status": "error", "error": prior_error}
        latest_memory = result.pop("_memory", None)
        messages = result.pop("_saved_messages", [])
        if audit:
            if result["status"] == "done":
                persisted_memory = latest_memory
                originals.extend(original_view(message) for message in messages)
            if row["check"] in answer_checks:
                result["provenance"] = audit_answer(
                    row["check"], latest_memory, originals, context_status=result.get("context_status"),
                )
        if result["status"] == "done":
            saved += 2
            if turn.check:
                result["score"] = score(turn.check, result["answer"], result["route"], result["citations"],
                                        golden.documents, retrieval=result["retrieval"])
        emit({**row, **result})


async def run_e2e(
    golden: Golden, cases: list[Case], strategies: list[str], repeats: int, jobs: int, output: Path, emit,
) -> None:
    gate = asyncio.Semaphore(jobs)

    async def run(cases: list[Case], strategy: str, trial: int, name: str) -> None:
        server = Server(output / "stores" / f"{trial}-{strategy}-{name}", strategy)
        try:
            async with gate:
                client = await server.open()
                kb = await _request(client, "POST", "/knowledge-bases", json={"name": "上海图书馆读者服务"})
                docs = await _index(client, kb["id"], golden, cases[0].documents or list(golden.documents))
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            for case in cases:
                for control, turns in ((False, case.turns), (True, case.other_session)):
                    for index, turn in enumerate(turns, 1):
                        emit({**_row(case, strategy, trial, index, turn, control), "status": "error", "error": error})
        else:
            async def ask_case(case: Case) -> None:
                async with gate:
                    if case.other_session:
                        await _conversation(server, client, kb["id"], docs.copy(), golden, case, case.other_session,
                                            strategy, trial, emit, control=True)
                    await _conversation(server, client, kb["id"], docs.copy(), golden, case, case.turns,
                                        strategy, trial, emit)

            async with asyncio.TaskGroup() as group:
                for case in cases:
                    group.create_task(ask_case(case))
        finally:
            await server.close()

    shared = [case for case in cases if not case.documents and not
              any(turn.replace_before or turn.restart_before for turn in (*case.turns, *case.other_session))]
    batches = [("corpus", shared)] if shared else []
    batches.extend((case.id, [case]) for case in cases if case not in shared)
    await asyncio.gather(*(run(batch, strategy, trial, name) for trial in range(1, repeats + 1)
                           for strategy in strategies for name, batch in batches))
