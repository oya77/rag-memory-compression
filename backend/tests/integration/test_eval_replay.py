"""核对固定回放采用的近期原文窗口。"""

import asyncio
from types import SimpleNamespace

from app.ai.memory.short_term.history import HistoryMessage, MemoryState, PreparedHistory, count_history
from app.modules.conversation.schemas import AskParams
from scripts.evals.replay import _comparison_window, _extractive_history, _with_recent


def test_recent_baseline_never_inherits_uncompressed_full_window():
    messages = tuple(HistoryMessage(index, "user" if index % 2 else "assistant", str(index)) for index in range(1, 13))
    rows = [{"role": item.role, "content": item.content} for item in messages]
    usage = {"input_tokens": 0, "output_tokens": 0}
    uncompressed = PreparedHistory(rows, MemoryState(),
                                   {"status": "unchanged", "retained_message_ids": list(range(1, 13))}, usage)
    recent = _comparison_window(uncompressed, messages, AskParams())
    assert [row["content"] for row in recent] == ["5", "6", "7", "8", "9", "10", "11", "12"]


def test_compared_methods_receive_identical_raw_window_with_own_summary():
    messages = (HistoryMessage(5, "user", "问题"), HistoryMessage(6, "assistant", "回答"))
    rows = [{"role": "user", "content": "问题"}, {"role": "assistant", "content": "回答"}]
    summary = {"role": "system", "content": "蓝杉 180 元"}
    prepared = PreparedHistory([summary, *rows], MemoryState(compressions=1),
                               {"status": "compressed", "retained_message_ids": [5, 6]}, {})
    window = _comparison_window(prepared, messages, AskParams())
    assert window == rows
    assert _with_recent(prepared, window) == [summary, *rows]


def test_extractive_replay_uses_shared_original_window_and_remaining_budget(monkeypatch):
    from app.ai.memory.long_term import llmlingua_adapter

    messages = (
        HistoryMessage(1, "user", "代号是蓝杉。"),
        HistoryMessage(2, "assistant", "已确认。"),
        HistoryMessage(3, "user", "最新预算为 180 元。"),
        HistoryMessage(4, "assistant", "收到。"),
    )
    params = AskParams(trigger_tokens=200, target_tokens=100, keep_turns=1)
    recent = [{"role": message.role, "content": message.content} for message in messages[2:]]
    calls = []

    async def extract(older, budget):
        calls.append((older, budget))
        return SimpleNamespace(
            text="蓝杉", items=[{"text": "蓝杉", "source_message_ids": [1]}],
            metrics={"classifier_windows": 1}, model="encoder", revision="snapshot",
        )

    monkeypatch.setattr(llmlingua_adapter, "compress_history", extract)
    reference = PreparedHistory(recent, MemoryState(), {"status": "compressed"}, {})
    result = asyncio.run(_extractive_history(messages, MemoryState(), reference, recent, params))
    assert calls == [(messages[:2], params.target_tokens - count_history(messages[2:], ""))]
    assert result.trace["status"] == "compressed"
    assert result.trace["retained_message_ids"] == [3, 4]
    assert result.trace["llmlingua"]["revision"] == "snapshot"
    assert result.memory.summary_items[0]["source_message_ids"] == [1]
    assert result.messages[-2:] == recent
    unchanged = PreparedHistory(recent, MemoryState(), {"status": "unchanged"}, {})
    following = asyncio.run(_extractive_history(messages, result.memory, unchanged, recent, params))
    assert following.messages == result.messages
    assert following.trace["status"] == "unchanged"
    assert len(calls) == 1
