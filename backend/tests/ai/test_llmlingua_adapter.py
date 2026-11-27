"""锁定抽取式压缩的预算与原文偏移，并可验证本地官方 checkpoint。"""

import asyncio
import os

import pytest

from app.ai.llm.providers import dashscope as model
from app.ai.memory.long_term import llmlingua_adapter as adapter
from app.ai.memory.short_term.history import HistoryMessage, count_history, summary_label


def test_compression_returns_only_contiguous_source_spans_within_exact_budget(monkeypatch):
    monkeypatch.setattr(model, "token_count", len)
    messages = (
        HistoryMessage(7, "user", "甲乙丙\t丁é"),
        HistoryMessage(13, "assistant", "重复的丙"),
    )

    def scores(_messages):
        return [
            adapter.Word(0, 0, 0, 1, 0.6),
            adapter.Word(0, 2, 2, 3, 0.99),
            adapter.Word(0, 3, 4, 6, 0.98),
            adapter.Word(1, 3, 3, 4, 0.5),
        ], 11, 15.0, 2.0

    monkeypatch.setattr(adapter, "_score_words", scores)
    budget = len(summary_label) + 4
    compressed = asyncio.run(adapter.compress_history(messages, budget))

    assert compressed.text == "丙\t丁é"
    assert compressed.items == [{"text": "丙\t丁é", "source_message_ids": [7], "source_start": 2, "source_end": 6}]
    assert compressed.metrics["output_tokens"] == budget
    assert compressed.metrics["classifier_input_tokens"] == 11
    assert compressed.metrics["called_model"] is True


def test_no_room_for_an_extract_skips_loading_optional_model(monkeypatch):
    monkeypatch.setattr(model, "token_count", len)

    def unexpected(_messages):
        pytest.fail("无摘要预算时不应加载模型")

    monkeypatch.setattr(adapter, "_score_words", unexpected)
    compressed = asyncio.run(adapter.compress_history(
        (HistoryMessage(5, "user", "历史记录"),), len(summary_label),
    ))

    assert compressed.items == []
    assert compressed.metrics["output_tokens"] == 0
    assert compressed.metrics["classifier_input_tokens"] == 0
    assert compressed.metrics["called_model"] is False


@pytest.mark.skipif(os.getenv("RAG_VERIFY_LLMLINGUA2") != "1", reason="需要可选依赖和已下载的微软权重")
def test_real_multilingual_checkpoint_prunes_chinese_history():
    messages = (
        HistoryMessage(11, "user", "活动代号是蓝杉，最新预算为 180 元。准备好场地后，我们再核对详细安排。"),
        HistoryMessage(28, "assistant", "Alice confirmed the meeting. 周一下午交付，后续可一起核对安排。"),
    )
    budget = 30
    compressed = asyncio.run(adapter.compress_history(messages, budget))

    assert compressed.revision == "5f0c82792b7ea14c6484e015b6a072009496b7f2"
    assert compressed.metrics["called_model"] is True
    assert compressed.metrics["classifier_input_tokens"] > 0
    assert compressed.items
    assert 0 < count_history((), compressed.text) == compressed.metrics["output_tokens"] <= budget
    source = {item.id: item.content for item in messages}
    for item in compressed.items:
        message_id, = item["source_message_ids"]
        assert source[message_id][item["source_start"]:item["source_end"]] == item["text"]
