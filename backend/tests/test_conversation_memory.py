"""用确定性计数验证滚动摘要的窗口、覆盖进度和失败回退。"""

import asyncio

import pytest

from app.core.exceptions.errors import BusinessError
from app.integrations import model
from app.modules.conversation.memory import HistoryMessage, MemoryState, prepare_history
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


def test_compression_starts_above_threshold_and_preserves_recent_turns(monkeypatch):
    calls = []

    async def complete(messages, *, purpose):
        calls.append(messages)
        return model.ModelResult("当前仅使用 2026 版资料。", 6200, 20)

    monkeypatch.setattr(model, "complete", complete)
    base = (("旧条件：2025 版。" + "甲" * 5900, "旧条件已确认。"), ("改用 2026 版。", "新条件已确认。"))
    recent = tuple((f"近期问题 {i}", f"近期回答 {i}") for i in range(4))
    padding = 6000 - sum(len(part) for turn in (*base, *recent) for part in turn)
    params = AskParams()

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
    assert compressed.memory.covered_message_id == 4
    assert compressed.memory.before_tokens == 6001
    assert compressed.memory.after_tokens == sum(len(item["content"]) for item in compressed.messages)
    assert compressed.memory.after_tokens <= 3000
    assert compressed.memory.retained_turns == 4
    assert compressed.memory.compressions == 1
    assert compressed.usage["input_tokens"] == 6200
    assert compressed.usage["output_tokens"] == 20


def test_oversized_turn_keeps_progress_on_failure_and_can_be_retried(monkeypatch):
    async def failed(messages, *, purpose):
        raise BusinessError(502, "摘要服务暂时不可用")

    received = []

    async def complete(messages, *, purpose):
        received.extend(messages)
        return model.ModelResult("新条件为 2026。", 330, 8)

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

    monkeypatch.setattr(model, "complete", complete)
    retried = asyncio.run(prepare_history(messages, fallback.memory, params))
    prompt = "\n".join(message["content"] for message in received)
    assert "旧条件为 2025。" in prompt
    assert "把年份改成 2026。" in prompt
    assert "采用 2026 版。" in prompt
    assert prompt.count("甲") == 13000
    assert prompt.count("乙") == 135
    assert retried.memory.summary == "新条件为 2026。"
    assert retried.memory.covered_message_id == 4
    assert retried.memory.retained_turns == 0
    assert retried.memory.compressions == 2
    assert retried.memory.after_tokens <= params.target_tokens
    assert retried.usage["input_tokens"] == 660
    assert retried.usage["output_tokens"] == 16
