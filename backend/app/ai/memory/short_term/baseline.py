"""完整历史和近期窗口共用的上下文准备。"""

from dataclasses import replace

from app.ai.memory.short_term import history as memory
from app.ai.memory.progress import Progress, begin, report
from app.modules.conversation.schemas import AskParams


def baseline_history(
    messages: tuple[memory.HistoryMessage, ...], params: AskParams, method: str,
    *, matched_ids: list[int] | None = None, progress: Progress | None = None, state: memory.MemoryState | None = None,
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
    changed = len(recent) < len(messages)
    prior = state or memory.MemoryState()
    evicted = messages[:len(messages) - len(recent)]
    next_state = replace(prior, summary="", summary_items=[], covered_message_id=evicted[-1].id if evicted else None,
                         history_tokens=after, before_tokens=before, after_tokens=after,
                         retained_turns=len(recent) // 2, compressions=prior.compressions + int(changed))
    return memory.assemble_history(
        recent, "", next_state,
        {"status": "truncated" if changed else "unchanged", "before_tokens": before, "after_tokens": after,
         "covered_message_id": next_state.covered_message_id, "compressions": next_state.compressions,
         "retained_turns": len(recent) // 2, "retained_message_ids": [item.id for item in recent]},
        {"input_tokens": 0, "output_tokens": 0}, progress, started=started,
    )
