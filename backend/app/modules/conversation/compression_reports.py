"""从已提交的问答恢复自动报告，并单独持久化手动压缩。"""

from dataclasses import asdict
from datetime import datetime
from time import perf_counter

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.memory.long_term.compression import prepare_mem0
from app.ai.memory.short_term import history
from app.ai.memory.short_term.history import PreparedHistory, count_history
from app.core.database.mixins import beijing
from app.core.database.transaction import transactional
from app.core.exceptions.errors import BusinessError
from app.modules.conversation import service
from app.modules.conversation.compression_models import CompressionRun
from app.modules.conversation.models import Conversation, Message, QaRun
from app.modules.conversation.schemas import AskParams
from app.modules.conversation.usage import conversation_usage


def _usage(tokens: dict) -> dict:
    used_in = tokens.get("input_tokens")
    used_out = tokens.get("output_tokens")
    return {"input_tokens": used_in, "output_tokens": used_out,
            "total_tokens": used_in + used_out if type(used_in) is int and type(used_out) is int else None}


def _report(
    *, record_id: int, source: str, method: str, created_at: datetime, trace: dict,
    params: dict, tokens: dict, message_id: int | None = None,
) -> dict:
    before, after = trace.get("before_tokens"), trace.get("after_tokens")
    saved = before - after if type(before) is int and type(after) is int else None
    return {
        "id": f"{source}:{record_id}", "source": source, "status": trace["status"],
        "method": method, "created_at": service._time(created_at),
        "before_tokens": before, "after_tokens": after, "saved_tokens": saved,
        "savings_ratio": saved / before if saved is not None and before else None,
        "usage": _usage(tokens), "params": params,
        "comparison": trace.get("comparison"), "warning": trace.get("warning"),
        "elapsed_ms": trace.get("elapsed_ms"), "mem0": trace.get("mem0"), "llmlingua": trace.get("llmlingua"),
        "message_id": message_id,
    }


def _manual_report(run: CompressionRun) -> dict:
    return _report(record_id=run.id, source="manual", method=run.method, created_at=run.created_at,
                   trace=run.trace, params=run.params, tokens=run.tokens)


async def list_reports(db: AsyncSession, conversation_id: int) -> list[dict]:
    await service._get_conversation(db, conversation_id)
    automatic = await db.execute(
        select(QaRun.id, QaRun.created_at, QaRun.trace["context"], QaRun.params, QaRun.tokens["summary"], Message.id)
        .join(Message, QaRun.message_id == Message.id)
        .where(Message.conversation_id == conversation_id, Message.is_deleted.is_(False), QaRun.is_deleted.is_(False),
               QaRun.trace["context"]["status"].as_string().in_(("compressed", "truncated", "fallback")))
    )
    reports = []
    for id, created_at, trace, params, usage, message_id in automatic:
        check = trace.get("pipeline", {}).get("history_check", {})
        if trace["status"] == "fallback" and check.get("should_compress") is False:
            continue
        reports.append(_report(record_id=id, source="automatic", method=trace.get("compression_method", "rolling"),
                               created_at=created_at, trace=trace, params=params, tokens=usage or {},
                               message_id=message_id))
    manual = await db.scalars(
        select(CompressionRun).where(CompressionRun.conversation_id == conversation_id, CompressionRun.is_deleted.is_(False))
    )
    reports.extend(_manual_report(run) for run in manual)
    return sorted(reports, key=lambda item: (item["created_at"], int(item["id"].partition(":")[2])), reverse=True)


def _snapshot(tokens: int, state: history.MemoryState, ids: list[int]) -> dict:
    return {"tokens": tokens, "summary": state.summary, "summary_items": state.summary_items, "message_ids": ids}


@transactional(channel="qa")
async def _save_manual(
    db: AsyncSession, context: service.AskContext, params: AskParams, before: int,
    prepared: PreparedHistory | None, elapsed_ms: float,
) -> dict:
    changed = await db.execute(
        update(Conversation)
        .where(Conversation.id == context.conversation_id, Conversation.revision == context.revision,
               Conversation.is_deleted.is_(False), Conversation.archived.is_(False))
        .values(revision=Conversation.revision + 1, updated_at=datetime.now(beijing))
    )
    if not changed.rowcount:
        raise BusinessError(409, "会话在压缩期间已更新，请重新压缩")
    row = await service._get_conversation(db, context.conversation_id)
    await service.open_conversation_scope(db, row)

    snapshot = _snapshot(before, context.memory, [message.id for message in context.messages])
    trace = {
        "status": "skipped", "before_tokens": before, "after_tokens": before,
        "comparison": {"before": snapshot, "after": snapshot}, "elapsed_ms": elapsed_ms,
    }
    state = context.memory
    switched = row.compression_method != context.compression_method
    tokens = _usage({"input_tokens": 0, "output_tokens": 0})
    if prepared is None:
        trace["warning"] = "完整历史方案保留全部原文" if context.compression_method == "full" else "当前历史已在压缩目标内"
    else:
        tokens = _usage(prepared.usage)
        if "mem0" in prepared.trace:
            trace["mem0"] = prepared.trace["mem0"]
        if "llmlingua" in prepared.trace:
            trace["llmlingua"] = prepared.trace["llmlingua"]
        if prepared.trace["status"] in ("compressed", "truncated", "unchanged"):
            state = prepared.memory
            await service._validate_sources(db, context, state)
            trace.update(status="skipped" if prepared.trace["status"] == "unchanged" else prepared.trace["status"],
                         after_tokens=prepared.trace["after_tokens"])
            trace["comparison"]["after"] = _snapshot(trace["after_tokens"], state, prepared.trace["retained_message_ids"])
        else:
            trace.update(status="fallback", warning="本次压缩未完成，已保留现有会话历史")

    if trace["status"] == "fallback" and switched:
        state = service._memory_state(await service._get_memory(db, context.conversation_id))
    elif trace["status"] != "fallback" and (prepared is not None or switched):
        saved = await service._get_memory(db, context.conversation_id)
        service._set_memory(db, context.conversation_id, saved, asdict(state))
        row.compression_method = context.compression_method

    run = CompressionRun(conversation_id=context.conversation_id, method=context.compression_method,
                         params=params.model_dump(), trace=trace, tokens=tokens)
    db.add(run)
    await db.flush()
    return {"report": _manual_report(run), "memory": service._memory_view(asdict(state)),
            "compression_method": row.compression_method,
            "token_usage": await conversation_usage(db, context.conversation_id)}


async def compress_now(db: AsyncSession, conversation_id: int, params: AskParams, *, method: str | None = None) -> dict:
    async with service.ask_guard(conversation_id):
        context = await service.get_ask_context(db, conversation_id, compression_method=method)
        started = perf_counter()
        before = count_history(context.messages, context.memory.summary)
        prepared = None
        if context.compression_method == "recent":
            from app.ai.memory.short_term.baseline import baseline_history

            prepared = baseline_history(context.messages, params, "recent", state=context.memory)
        elif before > params.target_tokens and context.compression_method != "full":
            if context.compression_method == "mem0":
                scope = f"kb-{context.knowledge_base_id}-session-{conversation_id}"
                prepared = await prepare_mem0(context.messages, context.memory, params, current_question="",
                                              scope=scope, manual=True)
            elif context.compression_method == "llmlingua":
                from app.ai.memory.long_term.llmlingua_history import prepare_history

                prepared = await prepare_history(context.messages, context.memory, params, manual=True)
            else:
                prepared = await history.prepare_history(context.messages, context.memory, params, manual=True)
        return await _save_manual(db, context, params, before, prepared, round((perf_counter() - started) * 1000, 2))
