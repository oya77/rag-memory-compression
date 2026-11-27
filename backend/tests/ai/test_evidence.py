"""验证引用修复只影响证据标记，并使用本轮的原文出处。"""

import asyncio
import json

import pytest

from app.ai.llm.base import ModelResult
from app.ai.rag.generation import evidence
from app.core.exceptions.errors import BusinessError


def _chunk(number, text):
    return {"number": number, "text": text, "file_name": "当前规则.md", "section": "借阅", "page": None}


def _repair(answer, chunks):
    return asyncio.run(evidence.repair_citations(answer, chunks, question="本次能借几册、借几天？", query="普通图书借阅"))


def test_adds_confirmed_source_to_missing_field_using_one_call(monkeypatch):
    calls = []

    async def complete(messages, *, purpose):
        assert purpose == "citation"
        calls.append(json.loads(messages[-1]["content"]))
        return ModelResult('{"1":[{"number":1,"quote":"普通图书每次最多借 5 册"}]}', 240, 24)

    monkeypatch.setattr(evidence.model, "complete", complete)
    answer = "册数：5\n借阅期：28天 [1]"
    chunks = [_chunk(1, "普通图书每次最多借 5 册，借阅期为 28 天。")]
    result = _repair(answer, chunks)
    assert result == evidence.CitationRepair("册数：5 [1]\n借阅期：28天 [1]", 240, 24, True)
    assert len(calls) == 1
    assert calls[0]["lines"] == [{"id": "1", "text": "册数：5"}]
    assert calls[0]["answer"] == answer
    assert calls[0]["search_query"] == "普通图书借阅"


@pytest.mark.parametrize(("answer", "cleaned"), [
    ("资料未提及馆内是否提供充电宝租赁服务 [1][2][3][4]。", "资料未提及馆内是否提供充电宝租赁服务。"),
    ("自习区最多预约90分钟 [1]，资料没有说明会员年费 [2]。", "自习区最多预约90分钟 [1]，资料没有说明会员年费。"),
    ("会员年费：未明确 [1]。\r\n少儿图书不可续借。[2]", "会员年费：未明确。\r\n少儿图书不可续借。[2]"),
])
def test_strips_only_clear_evidence_gap_citations_without_model_call(monkeypatch, answer, cleaned):
    async def complete(*args, **kwargs):
        pytest.fail("明确缺证或已有出处的分句不应调用模型")

    monkeypatch.setattr(evidence.model, "complete", complete)
    chunks = [_chunk(number, f"主题 {number} 对应的原文") for number in range(1, 5)]
    assert _repair(answer, chunks) == evidence.CitationRepair(cleaned)


def test_cites_supported_negative_and_preserves_markdown_and_punctuation(monkeypatch):
    async def complete(messages, *, purpose):
        payload = json.loads(messages[-1]["content"])
        assert payload["lines"] == [{"id": "1", "text": "少儿图书不可续借"}]
        return ModelResult('```json\n{"1":[{"number":2,"quote":"少儿图书不可续借"}]}\n```', 80, 9)

    monkeypatch.setattr(evidence.model, "complete", complete)
    answer = "## 借阅规则\r\n少儿图书不可续借 [99]。\r\n```python\nitem = data[99]\n```"
    chunks = [_chunk(1, "普通图书可续借一次。"), _chunk(2, "在馆规则：少儿图书不可续借。")]
    result = _repair(answer, chunks)
    assert result.text == "## 借阅规则\r\n少儿图书不可续借 [2]。\r\n```python\nitem = data[99]\n```"


@pytest.mark.parametrize("output", [
    "非 JSON",
    '{"2":[{"number":1,"quote":"借阅证仅在一楼办理"}]}',
    '{"1":[{"number":1,"quote":"普通图书最多可借 5 册"}]}',
    '{"1":[{"number":1,"quote":"5"}]}',
    '{"1":[{"number":9,"quote":"借阅证仅在一楼办理"}]}',
    '{"1":[{"number":true,"quote":"借阅证仅在一楼办理"}]}',
    '{"1":[1]}',
])
def test_rejects_unverified_number_and_phantom_quotes(monkeypatch, output):
    async def complete(messages, *, purpose):
        return ModelResult(output, 60, 12)

    monkeypatch.setattr(evidence.model, "complete", complete)
    answer = "册数：5"
    assert _repair(answer, [_chunk(1, "借阅证仅在一楼办理，窗口有 5 个。")]) == evidence.CitationRepair(
        answer, 60, 12, True,
    )


def test_provider_failure_keeps_local_cleanup_and_unknown_usage(monkeypatch):
    async def complete(messages, *, purpose):
        raise BusinessError(502, "模型暂时不可用")

    monkeypatch.setattr(evidence.model, "complete", complete)
    result = _repair("册数：5 [99]\n资料未提供年费 [1]。", [_chunk(1, "普通图书限借五册。")])
    assert result == evidence.CitationRepair("册数：5\n资料未提供年费。", None, None, True)
