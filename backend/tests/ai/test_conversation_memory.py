"""用确定性计数验证滚动摘要的窗口、覆盖进度和失败回退。"""

import asyncio
import json

import pytest

from app.ai.llm.providers import dashscope as model
from app.ai.memory.short_term.history import HistoryMessage, MemoryState, prepare_history
from app.core.exceptions.errors import BusinessError
from app.modules.conversation.schemas import AskParams


@pytest.fixture(autouse=True)
def fixed_tokenizer(monkeypatch):
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")


def _history(*turns):
    return tuple(
        HistoryMessage(index, "user" if index % 2 else "assistant", content)
        for index, content in enumerate((part for turn in turns for part in turn), start=1)
    )


def _result(*items, input_tokens=330, output_tokens=8):
    text = json.dumps({"items": [
        {"text": text, "source_message_ids": ids} for text, ids in items
    ]}, ensure_ascii=False)
    return model.ModelResult(text, input_tokens, output_tokens)


def test_compression_starts_above_threshold_and_preserves_recent_turns(monkeypatch):
    params = AskParams()
    assert (params.trigger_tokens, params.target_tokens, params.keep_turns) == (4000, 2000, 4)
    calls = []

    async def complete(messages, *, purpose):
        calls.append(messages)
        return _result(("当前仅使用 2026 版资料。", [3]), input_tokens=6200, output_tokens=20)

    monkeypatch.setattr(model, "complete", complete)
    base = (("旧条件：2025 版。" + "甲" * 3900, "旧条件已确认。"), ("改用 2026 版。", "新条件已确认。"))
    recent = tuple((f"近期问题 {i}", f"近期回答 {i}") for i in range(4))
    padding = params.trigger_tokens - sum(len(part) for turn in (*base, *recent) for part in turn)

    threshold = _history((base[0][0] + "甲" * padding, base[0][1]), base[1], *recent)
    exact = asyncio.run(prepare_history(threshold, MemoryState(), params))
    assert calls == []
    assert len(exact.messages) == len(threshold)
    assert exact.memory.compressions == 0

    over = _history((base[0][0] + "甲" * (padding + 1), base[0][1]), base[1], *recent)
    compressed = asyncio.run(prepare_history(over, MemoryState(), params, current_question="后续改用新标准。"))
    assert len(calls) == 1
    prompt = "\n".join(message["content"] for message in calls[0])
    assert prompt.index("旧条件：2025 版。") < prompt.index("改用 2026 版。")
    transcript, reference = prompt.split("更正参考（近期用户消息，仅用于去除已失效条件）")
    assert "近期问题 0" not in transcript
    assert "近期问题 0" in reference
    assert "后续改用新标准。" in reference
    assert compressed.messages[-8:] == [
        {"role": item.role, "content": item.content} for item in over[-8:]
    ]
    assert compressed.memory.summary == "当前仅使用 2026 版资料。"
    assert compressed.memory.summary_items == [
        {"text": "当前仅使用 2026 版资料。", "source_message_ids": [3]}
    ]
    assert compressed.trace["retained_message_ids"] == list(range(5, 13))
    assert compressed.memory.covered_message_id == 4
    assert compressed.memory.before_tokens == params.trigger_tokens + 1
    assert compressed.memory.after_tokens == sum(len(item["content"]) for item in compressed.messages)
    assert compressed.memory.after_tokens <= params.target_tokens
    assert compressed.memory.retained_turns == 4
    assert compressed.memory.compressions == 1
    assert compressed.usage["input_tokens"] == 6200
    assert compressed.usage["output_tokens"] == 20


def test_oversized_turn_keeps_progress_on_failure_and_can_be_retried(monkeypatch):
    async def failed(messages, *, purpose):
        raise BusinessError(502, "摘要服务暂时不可用")

    received = []

    async def complete(messages, *, purpose):
        received.append(messages[-1]["content"])
        return _result(("新条件为 2026。", [3]))

    monkeypatch.setattr(model, "complete", failed)
    params = AskParams(trigger_tokens=200, target_tokens=100)
    previous = MemoryState(
        summary="旧条件为 2025。", covered_message_id=2, before_tokens=220,
        after_tokens=80, retained_turns=1, compressions=1, history_tokens=200,
    )
    messages = (
        HistoryMessage(3, "user", "把年份改成 2026。" + "甲" * 13000),
        HistoryMessage(4, "assistant", "采用 2026 版。" + "乙" * 135),
    )

    fallback = asyncio.run(prepare_history(messages, previous, params))
    assert fallback.memory.summary == previous.summary
    assert fallback.memory.covered_message_id == previous.covered_message_id
    assert fallback.memory.before_tokens == previous.before_tokens
    assert fallback.memory.after_tokens == previous.after_tokens
    assert fallback.memory.compressions == previous.compressions
    assert sum(len(item["content"]) for item in fallback.messages) <= params.target_tokens
    assert fallback.usage == {"input_tokens": None, "output_tokens": None}

    monkeypatch.setattr(model, "complete", complete)
    retried = asyncio.run(prepare_history(messages, fallback.memory, params))
    prompt = "\n".join(received)
    assert "旧条件为 2025。" in prompt
    assert "把年份改成 2026。" in prompt
    assert "采用 2026 版。" in prompt
    assert prompt.count("甲") == 13000
    assert prompt.count("乙") == 135
    assert all("消息 3 · 用户" in batch for batch in received)
    assert retried.memory.summary == "新条件为 2026。"
    assert retried.memory.covered_message_id == 4
    assert retried.memory.retained_turns == 0
    assert retried.memory.compressions == 2
    assert retried.memory.after_tokens <= params.target_tokens
    assert retried.usage["input_tokens"] == 660
    assert retried.usage["output_tokens"] == 16


def test_recompression_uses_original_source_and_waits_for_the_correction_to_leave_the_window(monkeypatch):
    responses = iter([
        _result(("代号是蓝杉。", [1]), ("预算 300 元。", [1])),
        _result(("代号是蓝杉。", [])),
        _result(("代号是蓝杉。", [1]), ("预算 180 元。", [7])),
    ])

    async def complete(messages, *, purpose):
        return next(responses)

    monkeypatch.setattr(model, "complete", complete)
    params = AskParams(trigger_tokens=200, target_tokens=130, keep_turns=1)
    messages = _history(
        ("代号是蓝杉，预算 300 元。" + "甲" * 250, "好的"),
        ("今日事项", "收到"),
        ("一个无关话题" + "乙" * 220, "收到"),
        ("更正：预算 180 元。", "已更正"),
        ("另一个无关话题" + "丙" * 220, "收到"),
        ("继续聊", "收到"),
    )
    first = asyncio.run(prepare_history(messages[:4], MemoryState(), params))
    second = asyncio.run(prepare_history(messages[2:8], first.memory, params))
    third = asyncio.run(prepare_history(messages[6:], second.memory, params))

    assert second.memory.summary_items == [{"text": "代号是蓝杉。", "source_message_ids": [1]}]
    assert second.messages[-2]["content"] == "更正：预算 180 元。"
    assert third.memory.summary_items == [
        {"text": "代号是蓝杉。", "source_message_ids": [1]},
        {"text": "预算 180 元。", "source_message_ids": [7]},
    ]
    assert third.memory.compressions == 3


@pytest.mark.parametrize("source_ids", [[3], [99], [True], []])
def test_invalid_or_uncovered_sources_roll_back_the_whole_compression(monkeypatch, source_ids):
    async def complete(messages, *, purpose):
        return _result(("新摘要。", source_ids))

    monkeypatch.setattr(model, "complete", complete)
    messages = _history(("甲" * 300, "收到"), ("近期问题", "近期回答"))
    params = AskParams(trigger_tokens=200, target_tokens=100, keep_turns=1)
    state = MemoryState(summary="旧摘要。")

    prepared = asyncio.run(prepare_history(messages, state, params))

    assert prepared.trace["status"] == "fallback"
    assert prepared.memory == state
    assert prepared.usage["input_tokens"] == 660
    assert prepared.usage["output_tokens"] == 16


def test_rolling_retries_invalid_source_once_and_counts_both_model_calls(monkeypatch):
    attempts = []
    responses = iter([
        _result(("代号为蓝杉。", [3]), input_tokens=330, output_tokens=8),
        _result(("代号为蓝杉。", [1]), input_tokens=360, output_tokens=7),
    ])

    async def complete(messages, *, purpose):
        assert purpose == "summary"
        attempts.append(messages)
        return next(responses)

    monkeypatch.setattr(model, "complete", complete)
    messages = _history(("最初代号为蓝杉。" + "甲" * 300, "已确认"), ("近期问题", "近期回答"))
    params = AskParams(trigger_tokens=200, target_tokens=100, keep_turns=1)

    prepared = asyncio.run(prepare_history(messages, MemoryState(), params))

    assert prepared.trace["status"] == "compressed"
    assert prepared.memory.covered_message_id == 2
    assert prepared.memory.summary_items == [{"text": "代号为蓝杉。", "source_message_ids": [1]}]
    assert prepared.trace["retained_message_ids"] == [3, 4]
    assert prepared.usage == {"input_tokens": 690, "output_tokens": 15}
    assert len(attempts) == 2
    assert len(attempts[1]) == len(attempts[0]) == 2
    assert attempts[1][-1]["content"].startswith(attempts[0][-1]["content"])
    assert attempts[1][-1]["content"] != attempts[0][-1]["content"]


def test_summary_budget_drops_an_entire_item_and_its_sources(monkeypatch):
    async def complete(messages, *, purpose):
        return _result(("原代号。", [1]), ("一条太大的摘要" + "甲" * 150, [2]))

    monkeypatch.setattr(model, "complete", complete)
    messages = _history(("甲" * 300, "收到"), ("近期问题", "近期回答"))
    params = AskParams(trigger_tokens=200, target_tokens=100, keep_turns=1)

    prepared = asyncio.run(prepare_history(messages, MemoryState(), params))

    assert prepared.memory.summary_items == [{"text": "原代号。", "source_message_ids": [1]}]
    assert prepared.memory.summary == "原代号。"
    assert prepared.trace["summary_truncated"]


def test_legacy_text_remains_readable_without_invented_source_ids(monkeypatch):
    async def complete(messages, *, purpose):
        return _result(("旧摘要。", []), ("新条件。", [3]))

    monkeypatch.setattr(model, "complete", complete)
    messages = _history(("旧条件", "收到"), ("新条件" + "甲" * 300, "收到"))
    params = AskParams(trigger_tokens=200, target_tokens=100)
    state = MemoryState(summary="旧摘要。", covered_message_id=2)

    prepared = asyncio.run(prepare_history(messages[2:], state, params))

    assert prepared.memory.summary_items == [
        {"text": "旧摘要。", "source_message_ids": []},
        {"text": "新条件。", "source_message_ids": [3]},
    ]


def test_a_valid_empty_summary_advances_the_coverage_boundary(monkeypatch):
    async def complete(messages, *, purpose):
        return _result()

    monkeypatch.setattr(model, "complete", complete)
    messages = _history(("甲" * 300, "收到"), ("近期问题", "近期回答"))
    params = AskParams(trigger_tokens=200, target_tokens=100, keep_turns=1)

    prepared = asyncio.run(prepare_history(messages, MemoryState(), params))

    assert prepared.trace["status"] == "compressed"
    assert prepared.memory.covered_message_id == 2
    assert prepared.memory.summary_items == []
    assert len(prepared.messages) == 2
