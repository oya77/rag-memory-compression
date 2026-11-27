"""验证 Mem0 压缩的覆盖边界、条件更正和故障回退。"""

import asyncio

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
