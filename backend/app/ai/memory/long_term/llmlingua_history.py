"""滚动抽取历史，并将再次抽取的字符位置映射回最初的原话。"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.ai.memory.long_term.llmlingua_adapter import compress_history
from app.ai.memory.progress import Progress, begin, report
from app.ai.memory.short_term import history
from app.core.logging import get_logger

logger = get_logger("ai")

if TYPE_CHECKING:
    from app.modules.conversation.schemas import AskParams


async def prepare_history(
    messages: tuple[history.HistoryMessage, ...], state: history.MemoryState, params: AskParams,
    *, progress: Progress | None = None, manual: bool = False,
) -> history.PreparedHistory:
    before = history.count_history(messages, state.summary)
    started = begin(progress, "history_check")
    compress = before > (params.target_tokens if manual else params.trigger_tokens)
    report(progress, "history_check", "done", started=started, history_tokens=before,
           trigger_tokens=params.trigger_tokens, target_tokens=params.target_tokens, should_compress=compress)
    usage = {"input_tokens": 0, "output_tokens": 0}
    trace = {"status": "unchanged", "before_tokens": before, "after_tokens": before,
             "retained_turns": len(messages) // 2, "retained_message_ids": [m.id for m in messages],
             "covered_message_id": state.covered_message_id, "compressions": state.compressions}
    if not compress:
        report(progress, "history_split", "skipped")
        report(progress, "history_compress", "skipped", compression_method="llmlingua")
        return history.assemble_history(messages, state.summary, replace(state, history_tokens=before),
                                        trace, usage, progress)

    started = begin(progress, "history_split")
    start, cost = history.recent_window(messages, params.keep_turns,
                                       params.target_tokens - min(64, params.target_tokens // 4))
    recent, evicted = messages[start:], messages[:start]
    report(progress, "history_split", "done", started=started, retained_turns=len(recent) // 2,
           retained_message_ids=[m.id for m in recent], evicted_message_ids=[m.id for m in evicted])
    started = begin(progress, "history_compress", compression_method="llmlingua")
    try:
        origins = []
        for item in state.summary_items or []:
            ids = item.get("source_message_ids", [])
            offset = item.get("source_start")
            end = item.get("source_end")
            if len(ids) != 1 or type(offset) is not int or offset < 0 or end != offset + len(item["text"]):
                raise ValueError("旧抽取片段缺少可核对的原话范围，请重新应用压缩方式")
            origins.append((ids[0], offset, item["text"], item.get("source_role", "user")))
        origins.extend((m.id, 0, m.content, m.role) for m in evicted)
        inputs = tuple(history.HistoryMessage(index + 1, role, text)
                       for index, (_, _, text, role) in enumerate(origins))
        result = await compress_history(inputs, params.target_tokens - cost)
        items = []
        for item in result.items:
            index, = item["source_message_ids"]
            if type(index) is not int or not 1 <= index <= len(origins):
                raise ValueError("分类器返回无效的输入编号")
            source, offset, text, role = origins[index - 1]
            left, right = item["source_start"], item["source_end"]
            if not 0 <= left < right <= len(text) or text[left:right] != item["text"]:
                raise ValueError("分类器输出与会话原话不符")
            items.append({**item, "source_message_ids": [source], "source_start": offset + left,
                          "source_end": offset + right, "source_role": role})
        summary = history.summary_text(items)
        after = history.count_history(recent, summary)
        if after > params.target_tokens:
            raise ValueError("抽取结果超过历史预算")
        state = replace(state, summary=summary, summary_items=items,
                        covered_message_id=evicted[-1].id if evicted else state.covered_message_id,
                        before_tokens=before, after_tokens=after, retained_turns=len(recent) // 2,
                        compressions=state.compressions + 1, history_tokens=after)
        metrics = {**result.metrics, "model": result.model, "revision": result.revision}
        trace.update(status="compressed", after_tokens=after, retained_turns=state.retained_turns,
                     retained_message_ids=[m.id for m in recent], covered_message_id=state.covered_message_id,
                     compressions=state.compressions, llmlingua=metrics)
        report(progress, "history_compress", "done", started=started, compression_method="llmlingua",
               covered_message_id=state.covered_message_id, summary_items_count=len(items), llmlingua=metrics, **usage)
    except Exception as exc:
        logger.warning("LLMLingua-2 会话压缩失败 {}", type(exc).__name__)
        warning = "LLMLingua-2 压缩未完成，本轮使用预算内的近期历史。请检查本地权重和依赖后重试。"
        report(progress, "history_compress", "fallback", started=started, compression_method="llmlingua", warning=warning)
        recent, summary, turns = history.fallback_window(messages, state, params)
        trace.update(status="fallback", after_tokens=history.count_history(recent, summary), warning=warning,
                     retained_turns=turns, retained_message_ids=[m.id for m in recent])
        return history.assemble_history(recent, summary, state, trace, usage, progress)
    return history.assemble_history(recent, summary, state, trace, usage, progress)
