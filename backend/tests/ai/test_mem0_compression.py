"""验证 Mem0 压缩的覆盖边界、条件更正和故障回退。"""

import asyncio
import json

import pytest

from app.ai.llm.providers import dashscope as model
from app.ai.memory.short_term import history as memory
from app.modules.conversation.schemas import AskParams


def test_mem0_compresses_committed_older_turns_and_retires_corrected_value(monkeypatch):
    from app.ai.memory.long_term import compression as mem0_memory

    items = {}

    async def put(scope, key, text):
        record = (scope, key)
        old = record in items
        items[record] = text
        return not old

    async def recall(scope, keys, question, *, limit=20):
        return [key for key in keys if (scope, key) in items][:limit]

    async def complete(messages, *, purpose):
        assert purpose == "summary"
        if "更正预算" in messages[-1]["content"]:
            return model.ModelResult('{"items":[{"text":"预算 180 元","source_message_ids":[5]}]}', 40, 10)
        return model.ModelResult('{"items":[{"text":"预算 300 元","source_message_ids":[1]}]}', 35, 8)

    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "complete", complete)
    monkeypatch.setattr(mem0_memory.mem0_store, "put", put)
    monkeypatch.setattr(mem0_memory.mem0_store, "recall", recall)
    params = AskParams(trigger_tokens=200, target_tokens=150, keep_turns=1)
    message = memory.HistoryMessage
    initial = (
        message(1, "user", "预算 300 元。" + "甲" * 210), message(2, "assistant", "收到"),
        message(3, "user", "聊点别的"), message(4, "assistant", "好"),
    )
    later = (*initial[-2:], message(5, "user", "更正预算为 180 元。" + "乙" * 210),
             message(6, "assistant", "收到"), message(7, "user", "随便聊聊"), message(8, "assistant", "好"))

    async def scenario():
        first = await mem0_memory.prepare_mem0(initial, memory.MemoryState(), params, current_question="预算？", scope="one")
        assert first.memory.covered_message_id == 2
        assert first.memory.summary_items == [{"text": "预算 300 元", "source_message_ids": [1]}]
        assert first.trace["retained_message_ids"] == [3, 4]

        second = await mem0_memory.prepare_mem0(later, first.memory, params, current_question="预算？", scope="one")
        assert second.memory.covered_message_id == 6
        assert second.memory.summary_items == [{"text": "预算 180 元", "source_message_ids": [5]}]
        assert "300" not in str(second.messages)
        assert second.trace["after_tokens"] <= 150
        retry = await mem0_memory.prepare_mem0(later, first.memory, params, current_question="预算？", scope="one")
        assert retry.trace["mem0"]["written"] == 0

        async def failed(*args, **kwargs):
            raise RuntimeError("向量库不可用")

        monkeypatch.setattr(mem0_memory.mem0_store, "recall", failed)
        fallback = await mem0_memory.prepare_mem0(later, first.memory, params, current_question="预算？", scope="one")
        assert fallback.trace["status"] == "fallback"
        assert fallback.memory == first.memory
        assert "300" not in str(fallback.messages)

    asyncio.run(scenario())


@pytest.mark.parametrize("second_source_is_valid", [True, False])
def test_mem0_retries_invalid_sources_once_before_fallback(monkeypatch, second_source_is_valid):
    from app.ai.memory.long_term import compression as mem0_memory

    calls = []
    writes = []
    recalls = []

    async def complete(messages, *, purpose):
        assert purpose == "summary"
        calls.append(messages[-1]["content"])
        source = 3 if len(calls) == 2 and second_source_is_valid else 5
        content = json.dumps({"items": [{"text": "新代号为绿荷。", "source_message_ids": [source]}]}, ensure_ascii=False)
        return model.ModelResult(content, 120 + len(calls), 8)

    async def put(_scope, _key, text):
        writes.append(text)
        return True

    async def recall(_scope, keys, _question, *, limit=20):
        recalls.append(keys)
        return keys[:limit]

    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")
    monkeypatch.setattr(model, "complete", complete)
    monkeypatch.setattr(mem0_memory.mem0_store, "put", put)
    monkeypatch.setattr(mem0_memory.mem0_store, "recall", recall)

    previous = {"text": "原代号为蓝杉。", "source_message_ids": [1]}
    state = memory.MemoryState(
        summary=previous["text"], summary_items=[previous], mem0_records=[{**previous, "key": "old"}],
        covered_message_id=2, compressions=1,
    )
    messages = (
        memory.HistoryMessage(3, "user", "新代号为绿荷。" + "甲" * 211),
        memory.HistoryMessage(4, "assistant", "收到。"),
        memory.HistoryMessage(5, "user", "换个话题。"),
        memory.HistoryMessage(6, "assistant", "好。"),
    )
    params = AskParams(trigger_tokens=200, target_tokens=150, keep_turns=1)
    result = asyncio.run(mem0_memory.prepare_mem0(messages, state, params, current_question="代号？", scope="one"))

    assert len(calls) == 2
    assert calls[0] in calls[1]
    assert "摘要出处超出允许范围" in calls[1]
    assert result.usage == {"input_tokens": 243, "output_tokens": 16}
    if second_source_is_valid:
        assert result.trace["status"] == "compressed"
        assert result.memory.covered_message_id == 4
        assert result.memory.summary_items == [{"text": "新代号为绿荷。", "source_message_ids": [3]}]
        assert writes == ["新代号为绿荷。"] and len(recalls) == 1
    else:
        assert result.trace["status"] == "fallback"
        assert result.memory == state
        assert not writes and not recalls
