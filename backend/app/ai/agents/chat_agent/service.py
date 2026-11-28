"""组织会话历史、对话分流、证据回答和 SSE 事件。"""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from contextlib import aclosing
from time import perf_counter

from fastapi.encoders import jsonable_encoder
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.llm.providers import dashscope as model
from app.ai.memory.progress import Progress, begin, report
from app.ai.memory.short_term import history as memory
from app.ai.prompts.qa import answer_prompt, chat_prompt, route_prompt
from app.ai.prompts.qa import compose_messages as _messages
from app.ai.rag.generation.evidence import answer_citations, answer_input, repair_citations
from app.core import config
from app.core.exceptions.errors import BusinessError
from app.core.logging import get_logger
from app.modules.conversation import service as conversation
from app.modules.conversation.schemas import AskParams, AskRequest
from app.modules.knowledge import service as knowledge
from app.shared.utils.json import encode_json

logger = get_logger("ai")

greeting_pattern = re.compile(
    r"(?:你好(?:呀|啊|吗)?|您好|哈[喽啰]|嗨|早上好|上午好|中午好|下午好|晚上好|早安|晚安|hi|hey|hello)[\s!！?？,，.。~～]*",
    re.IGNORECASE,
)
source_pattern = re.compile(
    r"(?:根据|依据|按照|参考|查阅|查询|检索|查(?:一下)?|查看)"
    r"(?:本|当前|所选(?:的)?|这个|这份|这些|我上传的|已上传的|上传的|库内的)?"
    r"(?:知识库|文档|资料|文件)|(?:本|当前|这个)知识库(?:中|里|的)"
)
followup_pattern = re.compile(
    r"^(?:那|还有|那么|刚才|上一轮|上面|其中|这个|这项)"
    r".*?(?:多少|多久|哪些|哪几|哪一|哪条|什么|为什么|是否|是不是|有没有|怎么|如何|吗[？?。]?$)"
)
writing_pattern = re.compile(r"帮我写|请写|写一(?:篇|封|段|首)|创作|润色|改写|翻译")
cited_pattern = re.compile(r"\[[1-9]\d?\](?!\()")


def _elapsed(started: float) -> float:
    return round((perf_counter() - started) * 1000, 2)


def _event(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {encode_json(jsonable_encoder(payload))}\n\n"


def _step(name: str, status: str, details: dict | None = None) -> str:
    return _event("step", {**(details or {}), "step": name, "status": status})


def _sum_usage(values: list[int | None]) -> int | None:
    if any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def _usage(input_tokens: int | None = 0, output_tokens: int | None = 0) -> dict:
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": _sum_usage([input_tokens, output_tokens]),
    }


def _document_intent(question: str, history: list[dict[str, str]]) -> str | None:
    if source_pattern.search(question):
        return "explicit_evidence_request"
    if followup_pattern.search(question) and not writing_pattern.search(question):
        previous = next((message["content"] for message in reversed(history) if message["role"] == "assistant"), "")
        if cited_pattern.search(previous):
            return "cited_followup"
    return None


def _source_labels(sources: list[knowledge.SearchSource]) -> list[dict]:
    return [{"id": source.id, "name": source.name} for source in sources]


async def _route(
    question: str, history: list[dict[str, str]], *, rewrite: bool, sources: list[knowledge.SearchSource],
) -> tuple[str, dict, dict]:
    started = perf_counter()
    query, usage = question, _usage()
    trace = {
        "route": "chat", "status": "done", "model": None,
        "knowledge_base_ids": [source.id for source in sources], "knowledge_bases": _source_labels(sources),
    }
    fallback = _document_intent(question, history)
    if greeting_pattern.fullmatch(question):
        trace["reason"] = "greeting"
    elif not any(source.version_ids for source in sources):
        if fallback:
            trace["route"] = "knowledge"
        trace["reason"] = "no_documents"
    else:
        trace["model"] = config.auxiliary_model()
        current = encode_json({
            "question": question, "knowledge_bases": _source_labels(sources), "rewrite": rewrite and bool(history),
        })
        decision = None
        try:
            result = await model.complete(_messages(route_prompt, history, current), purpose="route")
        except BusinessError as exc:
            usage = _usage(None, None)
            warning = f"对话分流暂时不可用。{exc.detail}"
        else:
            usage = _usage(result.input_tokens, result.output_tokens)
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", result.text.strip(), flags=re.IGNORECASE)
            try:
                decision = json.loads(raw)
            except ValueError:
                pass
            warning = "对话分流结果无法识别。"
        if isinstance(decision, dict) and decision.get("route") in ("chat", "knowledge"):
            trace.update(route=decision["route"], reason="model_decision")
            rewritten = decision.get("query")
            if trace["route"] == "knowledge" and rewrite and history and isinstance(rewritten, str):
                query = rewritten.strip() or question
        else:
            trace.update(
                route="knowledge" if fallback else "chat", status="fallback",
                reason=fallback or "no_evidence_intent",
                warning=warning + ("使用原问题检索。" if fallback else "继续对话。"),
            )
    trace["elapsed_ms"] = _elapsed(started)
    return query, trace, usage


def _citation(chunk: dict, number: int) -> dict:
    return {
        "number": number,
        "document_id": chunk["document_id"],
        "version_id": chunk["version_id"],
        "knowledge_base_id": chunk["knowledge_base_id"],
        "knowledge_base_name": chunk["knowledge_base_name"],
        "file_name": chunk["filename"],
        "text": chunk["text"],
        "page": chunk.get("page"),
        "section": chunk.get("section"),
        "status": "current",
    }


async def _retrieve(db: AsyncSession, kb_ids: tuple[int, ...], query: str, top_k: int) -> dict:
    started = perf_counter()
    sources, chunks, embedded = await knowledge.retrieve_scoped_chunks(db, kb_ids, query, top_k)
    version_ids = [version_id for source in sources for version_id in source.version_ids]
    return {
        "status": "done" if version_ids else "skipped",
        "elapsed_ms": _elapsed(started),
        "top_k": top_k,
        "query": query,
        "version_ids": version_ids,
        "knowledge_base_ids": [source.id for source in sources],
        "knowledge_bases": [
            {"id": source.id, "name": source.name, "version_ids": list(source.version_ids)} for source in sources
        ],
        "model": model.embedding_model() if embedded else None,
        "embedding_input_tokens_estimate": model.token_count(query) if embedded else 0,
        "chunks": [
            {
                **_citation(chunk, number), "score": chunk.get("score"),
                "chunk_id": chunk.get("chunk_id"), "chunk_index": chunk.get("chunk_index"),
                "version_number": chunk.get("version_number"), "token_count": chunk.get("token_count"),
            }
            for number, chunk in enumerate(chunks, 1)
        ],
    }


def baseline_history(
    messages: tuple[memory.HistoryMessage, ...], params: AskParams, method: str,
    *, matched_ids: list[int] | None = None, progress: Progress | None = None,
) -> memory.PreparedHistory:
    started = begin(progress, "history_check")
    before = memory.count_history(messages, "")
    report(progress, "history_check", "done", started=started, history_tokens=before,
           trigger_tokens=params.trigger_tokens, target_tokens=params.target_tokens, should_compress=False)
    recent = messages
    if method == "recent":
        started = begin(progress, "history_split")
        if matched_ids is None:
            start, _ = memory.recent_window(messages, params.keep_turns, params.target_tokens)
            recent = messages[start:]
        else:
            chosen = set(matched_ids)
            recent = tuple(item for item in messages if item.id in chosen)
        retained = {item.id for item in recent}
        report(progress, "history_split", "done", started=started, retained_turns=len(recent) // 2,
               retained_message_ids=[item.id for item in recent],
               evicted_message_ids=[item.id for item in messages if item.id not in retained])
    else:
        report(progress, "history_split", "skipped")
    report(progress, "history_compress", "skipped", compression_method=method)
    started = begin(progress, "history_assemble")
    after = memory.count_history(recent, "")
    return memory.assemble_history(
        recent, "", memory.MemoryState(history_tokens=after),
        {"status": "unchanged", "before_tokens": before, "after_tokens": after,
         "retained_turns": len(recent) // 2, "retained_message_ids": [item.id for item in recent]},
        {"input_tokens": 0, "output_tokens": 0}, progress, started=started,
    )


async def _prepare_history(
    context: conversation.AskContext, params: AskParams, question: str, progress: Progress,
) -> memory.PreparedHistory:
    method = context.compression_method
    if method in {"full", "recent"}:
        return baseline_history(context.messages, params, method, progress=progress)
    if method == "mem0":
        from app.ai.memory.long_term.compression import prepare_mem0

        scope = f"kb-{context.knowledge_base_id}-session-{context.conversation_id}"
        return await prepare_mem0(context.messages, context.memory, params, current_question=question, scope=scope,
                                  progress=progress)
    return await memory.prepare_history(context.messages, context.memory, params, current_question=question,
                                        progress=progress)


async def ask_events(db: AsyncSession, context: conversation.AskContext, payload: AskRequest) -> AsyncIterator[str]:
    """逐步发送过程，完整答案和会话记忆提交成功后发送 done。"""
    started = perf_counter()
    question, params = payload.question, payload.params
    effective = params.model_dump()
    trace: dict = {}
    try:
        yield _event("started", {"conversation_id": context.conversation_id, "params": effective,
                                 "compression_method": context.compression_method, "scope": context.scope})

        yield _step("context", "running")
        step_started = perf_counter()
        pipeline = {}
        events: asyncio.Queue[tuple[str, str, dict] | None] = asyncio.Queue(maxsize=12)

        def publish(name: str, status: str, details: dict) -> None:
            events.put_nowait((name, status, details))

        async def prepare() -> memory.PreparedHistory:
            try:
                return await _prepare_history(context, params, question, publish)
            finally:
                events.put_nowait(None)

        pending = asyncio.create_task(prepare())
        try:
            while (update := await events.get()) is not None:
                step, status, details = update
                pipeline[step] = {**details, "status": status}
                yield _step(step, status, details)
        except BaseException:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            raise
        prepared = await pending
        trace["context"] = {
            **prepared.trace,
            "pipeline": pipeline,
            "compression_method": context.compression_method,
            "elapsed_ms": _elapsed(step_started),
            "model": config.auxiliary_model() if prepared.trace["status"] != "unchanged" else None,
        }
        if prepared.trace["status"] == "compressed":
            trace["context"]["comparison"] = {
                "before": {
                    "tokens": prepared.trace["before_tokens"],
                    "summary": context.memory.summary,
                    "message_ids": [message.id for message in context.messages],
                    "summary_items": context.memory.summary_items,
                },
                "after": {
                    "tokens": prepared.trace["after_tokens"],
                    "summary": prepared.memory.summary,
                    "message_ids": prepared.trace["retained_message_ids"],
                    "summary_items": prepared.memory.summary_items,
                },
            }
        context_status = "fallback" if prepared.trace["status"] == "fallback" else "done"
        yield _step("context", context_status, {
            **trace["context"], "compression_status": prepared.trace["status"],
        })

        yield _step("route", "running")
        if context.scope == "conversation":
            route_started = perf_counter()
            query, route_tokens = question, _usage()
            trace["route"] = {
                "route": "chat", "status": "done", "model": None, "reason": "ordinary_conversation",
                "knowledge_base_ids": [], "knowledge_bases": [], "elapsed_ms": _elapsed(route_started),
            }
        else:
            kb_ids = context.knowledge_base_ids or (context.knowledge_base_id,)
            async with db.begin():
                sources = await knowledge.get_search_sources(db, kb_ids)
            query, trace["route"], route_tokens = await _route(
                question, prepared.messages, rewrite=params.rewrite, sources=sources,
            )
        yield _step("route", trace["route"]["status"], trace["route"])

        direct = trace["route"]["route"] == "chat"
        chunks = []
        if not direct:
            trace["rewrite"] = {
                "status": "done" if query != question else "skipped",
                "original_question": question, "rewritten_question": query,
            }
            yield _step("rewrite", trace["rewrite"]["status"], trace["rewrite"])
            yield _step("retrieve", "running")
            trace["retrieve"] = await _retrieve(db, kb_ids, query, params.top_k)
            chunks = trace["retrieve"]["chunks"]
            yield _step("retrieve", trace["retrieve"]["status"], trace["retrieve"])

        yield _step("answer", "running")
        step_started = perf_counter()
        input_tokens = output_tokens = 0
        first_delta_ms = None
        if direct or chunks:
            input_tokens = output_tokens = None
            parts = []
            prompt = chat_prompt if direct else answer_prompt
            current = question if direct else answer_input(question, query, chunks)
            messages = _messages(prompt, prepared.messages, current)
            async with aclosing(model.stream(messages)) as stream:
                async for part in stream:
                    if part.input_tokens is not None:
                        input_tokens = (input_tokens or 0) + part.input_tokens
                    if part.output_tokens is not None:
                        output_tokens = (output_tokens or 0) + part.output_tokens
                    if part.text:
                        if first_delta_ms is None:
                            first_delta_ms = _elapsed(started)
                        parts.append(part.text)
                        yield _event("delta", {"text": part.text})
            answer = "".join(parts)
            if not answer.strip():
                raise BusinessError(502, "模型未返回有效回答，请重试")
        else:
            answer = "我在所选知识库里没找到能回答这个问题的资料。"
            first_delta_ms = _elapsed(started)
            yield _event("delta", {"text": answer})

        citation_review = None
        if chunks:
            reviewed_at = perf_counter()
            repaired = await repair_citations(answer, chunks, question=question, query=query)
            if repaired.attempted or repaired.text != answer:
                citation_review = {"elapsed_ms": _elapsed(reviewed_at), "used_model": repaired.attempted,
                                   "changed": repaired.text != answer}
            answer = repaired.text
            input_tokens = _sum_usage([input_tokens, repaired.input_tokens])
            output_tokens = _sum_usage([output_tokens, repaired.output_tokens])
        citations = answer_citations(answer, chunks)
        trace["answer"] = {
            "status": "done",
            "elapsed_ms": _elapsed(step_started),
            "model": config.chat_model() if direct or chunks else None,
            "citation_count": len(citations),
        }
        if citation_review:
            trace["answer"]["citation_review"] = citation_review
        trace["total_ms"] = _elapsed(started)
        trace["first_delta_ms"] = first_delta_ms
        yield _step("answer", "done", trace["answer"])

        summary_tokens = _usage(prepared.usage["input_tokens"], prepared.usage["output_tokens"])
        answer_tokens = _usage(input_tokens, output_tokens)
        usage_parts = (summary_tokens, route_tokens, answer_tokens)
        tokens = _usage(
            _sum_usage([usage["input_tokens"] for usage in usage_parts]),
            _sum_usage([usage["output_tokens"] for usage in usage_parts]),
        )
        tokens.update(summary=summary_tokens, route=route_tokens, answer=answer_tokens)
        save_started = perf_counter()
        yield _step("history_save", "running")
        try:
            done = await conversation.save_answer(
                db, context, question=question, answer=answer, citations=citations, params=effective,
                rewritten_question=query, trace=trace, tokens=tokens, memory=prepared.memory,
            )
        except Exception:
            yield _step("history_save", "error", {"elapsed_ms": _elapsed(save_started)})
            raise
        complete_ms = _elapsed(started)
        yield _step("history_save", "done", {**pipeline["history_save"], "elapsed_ms": _elapsed(save_started)})
        yield _event("done", {**done, "complete_ms": complete_ms})
    except BusinessError as exc:
        yield _event("error", {"message": exc.detail, "code": exc.status_code})
    except Exception:
        logger.exception("流式问答失败 conversation_id={}", context.conversation_id)
        yield _event("error", {"message": "问答暂时失败，请重试", "code": 500})
