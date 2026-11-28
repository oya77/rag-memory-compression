"""将移出近期窗口的会话历史提炼为可检索且可回查的 Mem0 要点。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from time import perf_counter
from typing import TYPE_CHECKING

from app.ai.llm.providers import dashscope as model
from app.ai.memory.long_term import mem0_store
from app.ai.memory.progress import Progress, begin, report
from app.ai.memory.short_term import history as memory
from app.core.logging import get_logger

if TYPE_CHECKING:
    from app.modules.conversation.schemas import AskParams

logger = get_logger("ai")


def _record(item: dict) -> dict:
    encoded = json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return {**item, "key": hashlib.sha256(encoded.encode()).hexdigest()}


def _item(record: dict) -> dict:
    return {"text": record["text"], "source_message_ids": record["source_message_ids"]}


async def _recall(scope: str, records: dict, question: str, metrics: dict, store: mem0_store.MemoryStore) -> list[dict]:
    if not records:
        return []
    started = perf_counter()
    metrics["embedding_tokens_estimate"] += model.token_count(question)
    try:
        keys = await store.recall(scope, list(records), question)
        return [records[key] for key in dict.fromkeys(keys) if key in records]
    finally:
        metrics["search_ms"] += round((perf_counter() - started) * 1000, 2)


async def _compress(
    scope: str, records: dict, evicted: tuple[memory.HistoryMessage, ...],
    recent: tuple[memory.HistoryMessage, ...], question: str, budget: int,
    usage: dict, metrics: dict, store: mem0_store.MemoryStore,
) -> tuple[dict, bool]:
    prior = list(records.values())
    if len(prior) > 20:
        changes = "\n".join(item.content for item in evicted if item.role == "user")
        prior = await _recall(scope, records, model.token_tail(changes, 1700) or question, metrics, store)
    prior = memory.fit_summary_items(prior, budget)
    proposed, clipped = await memory.summarize_history(
        evicted, recent, [_item(record) for record in prior], budget, usage, current_question=question,
        retry_invalid=True,
    )
    superseded = {record["key"] for record in prior}
    active = {key: record for key, record in records.items() if key not in superseded}
    started = perf_counter()
    try:
        for item in proposed:
            record = _record(item)
            key = record["key"]
            if key not in records and await store.put(scope, key, item["text"]):
                metrics["written"] += 1
                metrics["embedding_tokens_estimate"] += model.token_count(item["text"])
            active[key] = record
    finally:
        metrics["write_ms"] = round((perf_counter() - started) * 1000, 2)
    return active, clipped


async def prepare_mem0(
    messages: tuple[memory.HistoryMessage, ...], state: memory.MemoryState, params: AskParams,
    *, current_question: str, scope: str, matched_window: tuple[int, ...] | None = None,
    allow_compression: bool = True, progress: Progress | None = None,
    store: mem0_store.MemoryStore = mem0_store, manual: bool = False,
) -> memory.PreparedHistory:
    """评测可匹配滚动摘要的近期窗口，常规问答按当前会话预算选择。"""
    started = begin(progress, "history_check")
    before = memory.count_history(messages, state.summary)
    threshold = params.target_tokens if manual else params.trigger_tokens
    compress = matched_window is not None or (allow_compression and before > threshold)
    report(progress, "history_check", "done", started=started, history_tokens=before,
           trigger_tokens=params.trigger_tokens, target_tokens=params.target_tokens, should_compress=compress)
    usage: dict[str, int | None] = {"input_tokens": 0, "output_tokens": 0}
    metrics = {"written": 0, "recalled": 0, "write_ms": 0.0, "search_ms": 0.0, "embedding_tokens_estimate": 0}
    records = {record["key"]: record for record in state.mem0_records or []}
    split_started = begin(progress, "history_split") if compress else None
    compression_started = assembly_started = None
    try:
        if matched_window is not None:
            start = len(messages) - len(matched_window)
            if start < 0 or tuple(item.id for item in messages[start:]) != tuple(matched_window):
                raise ValueError("对照窗口必须是未覆盖历史的连续末尾")
        elif compress:
            start, _ = memory.recent_window(messages, params.keep_turns, params.target_tokens - min(64, params.target_tokens // 4))
        else:
            start = 0

        recent, evicted = messages[start:], messages[:start]
        recent_tokens = memory.count_history(recent, "")
        recent_ids = [message.id for message in recent]
        if compress:
            report(progress, "history_split", "done", started=split_started, retained_turns=len(recent) // 2,
                   retained_message_ids=recent_ids, evicted_message_ids=[message.id for message in evicted])
            split_started = None
            compression_started = begin(progress, "history_compress", compression_method="mem0")
        else:
            report(progress, "history_split", "skipped")
            report(progress, "history_compress", "skipped", compression_method="mem0")
            assembly_started = begin(progress, "history_assemble")
        budget = (params.target_tokens if compress else params.trigger_tokens) - recent_tokens
        if budget < 0:
            raise ValueError("近期原文已超过历史预算")
        clipped = False
        if evicted and compress:
            records, clipped = await _compress(scope, records, evicted, recent, current_question, budget, usage, metrics, store)

        if manual:
            # 手动报告展示预算内的已保存要点，下一次问答再按实际问题做向量召回。
            ranked = list(records.values())
        else:
            query = model.token_tail(current_question, 1500)
            ranked = await _recall(scope, records, query, metrics, store) if query and budget else []
        selected = [item for item in (_item(record) for record in ranked) if memory.fit_summary_items([item], budget)]
        selected = memory.fit_summary_items(selected, budget)
        metrics["previewed" if manual else "recalled"] = len(selected)
        covered = evicted[-1].id if evicted else state.covered_message_id
        if compress:
            report(progress, "history_compress", "done", started=compression_started, compression_method="mem0",
                   covered_message_id=covered, summary_items_count=len(selected), **usage)
            compression_started = None
            assembly_started = begin(progress, "history_assemble")
        summary = memory.summary_text(selected)
        after = memory.count_history(recent, summary)
        next_state = replace(state, summary=summary, summary_items=selected, history_tokens=after,
                             mem0_records=list(records.values()))
        if compress:
            next_state = replace(
                next_state, covered_message_id=covered,
                before_tokens=before, after_tokens=after, retained_turns=len(recent) // 2,
                compressions=state.compressions + 1,
            )
        return memory.assemble_history(recent, summary, next_state, {
            "status": "compressed" if compress else "unchanged", "before_tokens": before, "after_tokens": after,
            "retained_turns": len(recent) // 2, "retained_message_ids": recent_ids,
            "covered_message_id": next_state.covered_message_id, "compressions": next_state.compressions,
            "summary_truncated": clipped, "mem0": metrics,
        }, usage, progress, started=assembly_started)
    except Exception as exc:
        logger.warning("Mem0 历史压缩失败 {}", type(exc).__name__)
        warning = "Mem0 暂不可用，本轮使用预算内的近期原文。下一轮可重试压缩。"
        if split_started is not None:
            report(progress, "history_split", "fallback", started=split_started, warning=warning)
            report(progress, "history_compress", "skipped", compression_method="mem0")
        if compression_started is not None:
            report(progress, "history_compress", "fallback", started=compression_started, compression_method="mem0",
                   covered_message_id=state.covered_message_id, warning=warning, **usage)
        if assembly_started is None:
            assembly_started = begin(progress, "history_assemble")
        raw, _, retained = memory.fallback_window(messages, replace(state, summary="", summary_items=[]), params)
        return memory.assemble_history(raw, "", state, {
            "status": "fallback", "before_tokens": before, "after_tokens": memory.count_history(raw, ""),
            "retained_turns": retained, "retained_message_ids": [message.id for message in raw],
            "covered_message_id": state.covered_message_id, "compressions": state.compressions,
            "warning": warning, "mem0": metrics,
        }, usage, progress, started=assembly_started)
