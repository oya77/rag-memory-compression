"""用同一份原话、同一个问题独立运行各策略，不修改会话。"""

import asyncio
from contextlib import aclosing
from dataclasses import asdict, dataclass, field
from time import perf_counter
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.llm.providers import dashscope as model
from app.ai.memory.experiments.fixtures import demo_snapshot, fixture_id
from app.ai.memory.experiments.schemas import ExperimentRequest, Method
from app.ai.memory.experiments.scoring import score_demo
from app.ai.memory.long_term import mem0_store
from app.ai.memory.long_term.compression import prepare_mem0
from app.ai.memory.short_term import history as memory
from app.ai.prompts.qa import chat_prompt, compose_messages
from app.core import config
from app.core.exceptions.errors import BusinessError
from app.core.logging import get_logger
from app.modules.conversation import service as conversation
from app.modules.conversation.schemas import AskParams

logger = get_logger("ai")


def _usage(input_tokens: int | None = 0, output_tokens: int | None = 0) -> dict:
    return {"input_tokens": input_tokens, "output_tokens": output_tokens}


def _sum(first: int | None, second: int | None) -> int | None:
    return None if first is None or second is None else first + second


def _elapsed(started: float) -> float:
    return round((perf_counter() - started) * 1000, 2)


@dataclass(frozen=True)
class Snapshot:
    messages: tuple[memory.HistoryMessage, ...]
    recent: tuple[memory.HistoryMessage, ...]
    history_tokens: int
    compress: bool
    budget: int

    @property
    def recent_ids(self) -> list[int]:
        return [item.id for item in self.recent]


@dataclass(frozen=True)
class StrategyInput:
    raw: tuple[memory.HistoryMessage, ...]
    summary: str = ""
    summary_items: list[dict] = field(default_factory=list)
    compression_status: str = "skipped"
    compression_metrics: dict = field(default_factory=dict)


async def _prepare(
    method: Method, snapshot: Snapshot, question: str, params: AskParams, usage: dict,
) -> StrategyInput:
    if method == "recent":
        return StrategyInput(snapshot.recent)
    if method == "full" or not snapshot.compress:
        return StrategyInput(snapshot.messages)

    if method == "llmlingua":
        from app.ai.memory.long_term.llmlingua_adapter import compress_history

        old = snapshot.messages[:len(snapshot.messages) - len(snapshot.recent)]
        result = await compress_history(old, snapshot.budget)
        return StrategyInput(snapshot.recent, result.text, result.items, "compressed", {
            **result.metrics, "model": result.model, "revision": result.revision,
        })

    state = memory.MemoryState()
    if method == "mem0":
        scope = f"experiment-{uuid4().hex}"
        async with mem0_store.EphemeralStore() as store:
            prepared = await prepare_mem0(snapshot.messages, state, params, current_question=question,
                                          scope=scope, matched_window=tuple(snapshot.recent_ids), store=store)
    else:
        prepared = await memory.prepare_history(snapshot.messages, state, params, current_question=question)
    usage.update(prepared.usage)
    if prepared.trace["status"] != "compressed":
        raise BusinessError(502, prepared.trace.get("warning", "压缩未能完成"))
    if prepared.trace["retained_message_ids"] != snapshot.recent_ids:
        raise RuntimeError("压缩结果与实验窗口不一致")
    summary = prepared.memory.summary
    return StrategyInput(snapshot.recent, summary, prepared.memory.summary_items or [], "compressed",
                         prepared.trace.get("mem0", {}))


async def _run_strategy(
    method: Method, snapshot: Snapshot, question: str, params: AskParams, expected: list[dict] | None,
) -> dict:
    started = perf_counter()
    timing = {"prepare_ms": None, "first_delta_ms": None, "answer_first_delta_ms": None}
    compression = _usage()
    answer_usage = _usage()
    response = {"method": method, "status": "done", "check": {"status": "not_applicable", "items": []}}
    answer_started = None
    try:
        prepared = await _prepare(method, snapshot, question, params, compression)
        used = memory.count_history(prepared.raw, prepared.summary)
        if prepared.compression_status == "compressed" and used > params.target_tokens:
            raise BusinessError(502, "压缩方法返回的历史超出共同 token 预算")
        messages = compose_messages(chat_prompt, memory.model_messages(prepared.raw, prepared.summary), question)
        response.update(messages=messages, history_tokens=used, summary=prepared.summary,
                        summary_items=prepared.summary_items, compression_status=prepared.compression_status,
                        compression_metrics=prepared.compression_metrics,
                        retained_message_ids=[item.id for item in prepared.raw])
        timing["prepare_ms"] = _elapsed(started)

        parts = []
        answer_usage = _usage(None, None)
        answer_started = perf_counter()
        async with aclosing(model.stream(messages)) as stream:
            async for part in stream:
                for key in answer_usage:
                    if (tokens := getattr(part, key)) is not None:
                        answer_usage[key] = (answer_usage[key] or 0) + tokens
                if part.text:
                    if part.text.strip() and timing["first_delta_ms"] is None:
                        timing["first_delta_ms"] = _elapsed(started)
                        timing["answer_first_delta_ms"] = _elapsed(answer_started)
                    parts.append(part.text)
        answer = "".join(parts)
        if not answer.strip():
            raise BusinessError(502, "模型未返回有效回答")
        response["answer"] = answer
        if expected is not None:
            response["check"] = score_demo(answer, expected)
    except BusinessError as exc:
        unavailable = method == "llmlingua" and answer_started is None and exc.status_code == 503
        response.update(status="unavailable" if unavailable else "failed", error=exc.detail)
    except Exception as exc:
        logger.warning("会话压缩实验失败 method={} error_type={}", method, type(exc).__name__)
        response.update(status="failed", error="本次策略运行失败，请重试")

    if response["status"] != "done":
        if answer_started is None:
            response["compression_status"] = "unavailable" if response["status"] == "unavailable" else "failed"
        elif "answer" not in response:
            answer_usage = _usage(None, None)
    input_tokens = _sum(compression["input_tokens"], answer_usage["input_tokens"])
    output_tokens = _sum(compression["output_tokens"], answer_usage["output_tokens"])
    response["usage"] = {**_usage(input_tokens, output_tokens), "total_tokens": _sum(input_tokens, output_tokens),
                         "compression": compression, "answer": answer_usage}
    if timing["prepare_ms"] is None and answer_started is None:
        timing["prepare_ms"] = _elapsed(started)
    response["timing"] = {**timing, "total_ms": _elapsed(started)}
    return response


async def run_experiment(db: AsyncSession, request: ExperimentRequest) -> dict:
    expected = None
    snapshot_id = None
    if request.source == "demo":
        messages, demo_question, demo_expected = demo_snapshot()
        question = request.question or demo_question
        snapshot_id = fixture_id
        if question == demo_question:
            expected = demo_expected
    else:
        messages = await conversation.get_history_snapshot(db, request.conversation_id)
        question = request.question

    params = AskParams(trigger_tokens=request.trigger_tokens, target_tokens=request.target_tokens,
                       keep_turns=request.keep_turns)
    count = memory.count_history(messages, "")
    reserve = min(64, params.target_tokens // 4)
    start, recent_tokens = memory.recent_window(messages, params.keep_turns, params.target_tokens - reserve)
    snapshot = Snapshot(messages, messages[start:], count, count > params.trigger_tokens, params.target_tokens - recent_tokens)
    results = await asyncio.gather(*(_run_strategy(method, snapshot, question, params, expected)
                                    for method in request.methods))
    return {
        "source": request.source, "conversation_id": request.conversation_id, "snapshot_id": snapshot_id,
        "question": question, "trigger_tokens": params.trigger_tokens, "target_tokens": params.target_tokens,
        "keep_turns": params.keep_turns, "should_compress": snapshot.compress,
        "history_message_count": len(messages), "history_tokens": snapshot.history_tokens,
        "retained_message_ids": snapshot.recent_ids,
        "history_messages": [asdict(item) for item in messages],
        "chat_model": config.chat_model(), "auxiliary_model": config.auxiliary_model(), "results": results,
    }
