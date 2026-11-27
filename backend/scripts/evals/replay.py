"""固定历史和文档证据，比较各策略向模型提供的上下文。"""

import asyncio
from contextlib import aclosing
from dataclasses import replace
from time import perf_counter

from app.ai.agents.chat_agent import service as qa
from app.ai.prompts.qa import answer_prompt, chat_prompt
from app.ai.rag.generation.evidence import answer_citations, answer_input, repair_citations
from app.ai.llm.providers import dashscope as model
from app.ai.memory.long_term import mem0_store
from app.ai.memory.short_term.history import (
    HistoryMessage, MemoryState, PreparedHistory, count_history, model_messages, prepare_history,
)
from app.ai.rag.ingestion.parsing import parse_document
from app.core.exceptions.errors import BusinessError
from app.modules.conversation.schemas import AskParams

from .dataset import Case, Golden, Turn, expand
from .scoring import score

skip_usage = {"input_tokens": 0, "output_tokens": 0}
unknown_usage = {"input_tokens": None, "output_tokens": None}


def ms(started: float) -> float:
    return round((perf_counter() - started) * 1000, 2)


def _messages(history: tuple[HistoryMessage, ...]) -> list[dict[str, str]]:
    return [{"role": message.role, "content": message.content} for message in history]


def _uncovered(history: tuple[HistoryMessage, ...], state: MemoryState) -> tuple[HistoryMessage, ...]:
    return tuple(message for message in history if message.id > (state.covered_message_id or 0))


def _raw_window(prepared, available: tuple[HistoryMessage, ...]) -> list[dict[str, str]]:
    ids = prepared.trace.get("retained_message_ids")
    if ids is not None:
        return prepared.messages[-len(ids):] if ids else []
    wanted = [message for message in available if message.id > (prepared.memory.covered_message_id or 0)]
    return _messages(tuple(wanted))


def _comparison_window(prepared, available: tuple[HistoryMessage, ...], params: AskParams) -> list[dict[str, str]]:
    if prepared.trace["status"] in {"compressed", "fallback"}:
        return _raw_window(prepared, available)
    return qa.baseline_history(available, params, "recent").messages


def _with_recent(prepared, recent: list[dict[str, str]]) -> list[dict[str, str]]:
    raw_count = len(prepared.trace["retained_message_ids"])
    memory_count = len(prepared.messages) - raw_count
    return [*prepared.messages[:memory_count], *recent]


async def _extractive_history(
    full: tuple[HistoryMessage, ...], state: MemoryState, reference: PreparedHistory,
    recent: list[dict[str, str]], params: AskParams,
) -> PreparedHistory:
    triggered = reference.trace["status"] in {"compressed", "fallback"}
    if triggered or state.compressions:
        originals = full[len(full) - len(recent):]
        raw = tuple(replace(item, content=row["content"]) for item, row in zip(originals, recent, strict=True))
    else:
        raw = full
    older = full[:len(full) - len(raw)]
    before = count_history(_uncovered(full, state), state.summary)
    retained = [item.id for item in raw]
    metrics = {}
    if triggered and older:
        from app.ai.memory.long_term.llmlingua_adapter import compress_history

        budget = max(0, params.target_tokens - count_history(raw, ""))
        extracted = await compress_history(older, budget)
        if count_history(raw, extracted.text) > params.target_tokens:
            raise ValueError("LLMLingua-2 输出超过共享历史预算")
        state = replace(state, summary=extracted.text, summary_items=extracted.items,
                        covered_message_id=older[-1].id, compressions=state.compressions + 1)
        metrics = {**extracted.metrics, "model": extracted.model, "revision": extracted.revision}
    after = count_history(raw, state.summary)
    return PreparedHistory(
        model_messages(raw, state.summary), replace(state, history_tokens=after),
        {"status": "compressed" if metrics else "unchanged", "before_tokens": before, "after_tokens": after,
         "retained_message_ids": retained, "retained_turns": len(raw) // 2,
         "compressions": state.compressions, "covered_message_id": state.covered_message_id,
         "llmlingua": metrics},
        dict(skip_usage),
    )


def _chunks(golden: Golden, active: list[str]) -> list[dict]:
    chunks = []
    for key in active:
        document = golden.documents[key]
        parsed = parse_document(document.file, document.text.encode("utf-8"))
        for chunk in parsed.chunks:
            chunks.append({
                "number": len(chunks) + 1, "file_name": document.file, "text": chunk.text,
                "page": chunk.page, "section": chunk.section,
            })
    return chunks


async def _model_answer(turn: Turn, route: str, history: list[dict], chunks: list[dict]) -> dict:
    started = perf_counter()
    if route == "knowledge" and not chunks:
        answer = "当前知识库没有检索到能回答这个问题的资料。需要包含相关信息的文档才能确认。"
        return {"answer": answer, "answer_usage": dict(skip_usage), "ttft_ms": 0.0}
    current = turn.user if route == "chat" else answer_input(turn.user, turn.user, chunks)
    prompt = chat_prompt if route == "chat" else answer_prompt
    pieces = []
    usage = dict(unknown_usage)
    ttft = None
    async with aclosing(model.stream(qa._messages(prompt, history, current))) as stream:
        async for part in stream:
            for key in usage:
                count = getattr(part, key)
                if count is not None:
                    usage[key] = (usage[key] or 0) + count
            if part.text:
                if ttft is None:
                    ttft = ms(started)
                pieces.append(part.text)
    answer = "".join(pieces)
    if not answer.strip():
        raise RuntimeError("模型未返回有效回答")
    if route == "knowledge" and chunks:
        repaired = await repair_citations(answer, chunks, question=turn.user, query=turn.user)
        answer = repaired.text
        for key in usage:
            usage[key] = qa._sum_usage([usage[key], getattr(repaired, key)])
    return {"answer": answer, "answer_usage": usage, "ttft_ms": ttft}


async def _compare_answer(
    golden: Golden, turn: Turn, chunks: list[dict], history: list[dict], context_ms: float,
) -> dict:
    if turn.check is None:
        return {"status": "fixture_history", "answer_usage": None, "ttft_ms": None}
    check = turn.check
    started = perf_counter()
    try:
        result = await _model_answer(turn, check.route, history, chunks)
    except Exception as exc:
        return {"status": "error", "error": str(exc) or type(exc).__name__,
                "answer_usage": dict(unknown_usage), "ttft_ms": None,
                "elapsed_ms": round(context_ms + ms(started), 2)}
    citations = answer_citations(result["answer"], [dict(chunk) for chunk in chunks]) if check.route == "knowledge" else []
    first = result["ttft_ms"]
    return {
        **result, "status": "done", "route": check.route, "citations": citations,
        "ttft_ms": round(context_ms + first, 2) if first is not None else None,
        "elapsed_ms": round(context_ms + ms(started), 2),
        "score": score(check, result["answer"], check.route, citations, golden.documents),
    }


async def _conversation(
    golden: Golden, case: Case, turns: list[Turn], scope: str, strategies: list[str],
    emit, trial: int, *, control: bool = False,
) -> None:
    params = AskParams()
    full: tuple[HistoryMessage, ...] = ()
    states = {name: MemoryState() for name in ("rolling", "mem0", "llmlingua")}
    active = list(case.documents)
    chunks = _chunks(golden, active)
    needs_rolling = bool({"rolling", "recent", "mem0", "llmlingua"}.intersection(strategies))
    for index, turn in enumerate(turns, 1):
        if swap := turn.replace_before:
            active[active.index(swap.previous)] = swap.current
            chunks = _chunks(golden, active)

        prepared = {}
        contexts = {}
        extractive_error = None
        if needs_rolling:
            rolling_input = _uncovered(full, states["rolling"])
            started = perf_counter()
            rolling = await prepare_history(rolling_input, states["rolling"], params, current_question=turn.user)
            contexts["rolling"] = ms(started)
            prepared["rolling"] = rolling
            recent = _comparison_window(rolling, rolling_input, params)
        if "mem0" in strategies:
            from app.ai.memory.long_term.compression import prepare_mem0

            matched = rolling.trace.get("retained_message_ids") if rolling.trace.get("status") == "compressed" else None
            started = perf_counter()
            prepared["mem0"] = await prepare_mem0(
                _uncovered(full, states["mem0"]), states["mem0"], params,
                current_question=turn.user, scope=scope,
                matched_window=tuple(matched) if matched is not None else None,
                allow_compression=False,
            )
            contexts["mem0"] = ms(started)
        if "llmlingua" in strategies:
            started = perf_counter()
            try:
                prepared["llmlingua"] = await _extractive_history(full, states["llmlingua"], rolling, recent, params)
            except (BusinessError, ValueError) as exc:
                extractive_error = exc.detail if isinstance(exc, BusinessError) else str(exc)
            contexts["llmlingua"] = ms(started)

        output = {}
        for name in strategies:
            item = prepared.get(name)
            if name == "llmlingua" and extractive_error is not None:
                output[name] = ([], None, None)
                continue
            if item:
                history = item.messages
                if name != "llmlingua" and (rolling.memory.compressions or rolling.trace["status"] == "fallback"):
                    history = _with_recent(item, recent)
            elif name == "recent":
                history = recent
            else:
                history = _messages(full)
            output[name] = (history, item, asyncio.create_task(_compare_answer(
                golden, turn, chunks, history, contexts.get(name, 0.0),
            )))
        for name, (history, item, task) in output.items():
            result = await task if task is not None else {
                "status": "error", "error": extractive_error, "answer_usage": dict(unknown_usage),
                "ttft_ms": None, "elapsed_ms": contexts[name],
            }
            if item and result["status"] != "error":
                states[name] = item.memory
            emit({
                "mode": "replay", "case": case.id, "trial": trial, "strategy": name, "turn": index,
                "check": turn.check.id if turn.check else None, "expected_route": turn.check.route if turn.check else None,
                "critical": bool(turn.check and turn.check.critical),
                "early": bool(turn.check and turn.check.early), "control": control,
                "context_status": item.trace["status"] if item else ("error" if task is None else "baseline"),
                "context_ms": contexts.get(name, 0.0),
                "context_trace": item.trace if item else {},
                "history_tokens_estimate": sum(model.token_count(message["content"]) for message in history),
                "summary_usage": item.usage if item else dict(skip_usage), "route_usage": dict(skip_usage),
                "memory_usage": item.trace.get("mem0") if item else None,
                "embedding_input_tokens_estimate": 0,
                **result,
            })
        if needs_rolling and "rolling" not in strategies:
            states["rolling"] = rolling.memory
        full += (HistoryMessage(index * 2 - 1, "user", turn.user),
                 HistoryMessage(index * 2, "assistant", turn.assistant))
        for name, state in states.items():
            if name in strategies or name == "rolling" and needs_rolling:
                recent = _uncovered(full, state)
                states[name] = replace(state, history_tokens=count_history(recent, state.summary))


async def run_replay(
    golden: Golden, cases: list[Case], strategies: list[str], repeats: int, jobs: int, run_id: str, emit,
) -> None:
    gate = asyncio.Semaphore(jobs)

    async def run(case: Case, trial: int) -> None:
        async with gate:
            scope = f"eval:{run_id}:{trial}:{case.id}"
            if case.other_session:
                control = expand(case.other_session, golden.padding_text)
                await _conversation(golden, case, control, scope + ":control", strategies, emit, trial, control=True)
            turns = expand(case.turns, golden.padding_text)
            await _conversation(golden, case, turns, scope, strategies, emit, trial)

    try:
        async with asyncio.TaskGroup() as group:
            for trial in range(1, repeats + 1):
                for case in cases:
                    group.create_task(run(case, trial))
    finally:
        if "mem0" in strategies:
            await mem0_store.close()
