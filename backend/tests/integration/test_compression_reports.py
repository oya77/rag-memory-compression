"""验证独立压缩、自动报告与累计用量。"""

import json
import pytest

from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.rag.retrieval import qdrant
from app.main import create_app
from app.modules.conversation.usage import sum_usage
from app.ai.memory.long_term import llmlingua_history
from app.ai.memory.long_term.llmlingua_adapter import CompressionResult

root = "/api/v1/conversations"
params = {"trigger_tokens": 200, "target_tokens": 100, "keep_turns": 1}


def _data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def _provider(monkeypatch, source, *, invalid=False, fact="蓝杉预算 180 元"):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")

    async def stream(_):
        yield model.ModelDelta("收到。")
        yield model.ModelDelta("", 20, 4)

    async def complete(_, *, purpose):
        assert purpose == "summary"
        return model.ModelResult(
            "摘要无效" if invalid else json.dumps({"items": [
                {"text": fact, "source_message_ids": source},
            ]}, ensure_ascii=False), 9, 3,
        )

    monkeypatch.setattr(model, "stream", stream)
    monkeypatch.setattr(model, "complete", complete)


def _ask(client, url, question):
    response = client.post(f"{url}/ask", json={"question": question, "params": params})
    assert response.status_code == 200, response.text
    for event in response.text.split("\n\n"):
        if event.startswith("event: done\n"):
            return json.loads(event.split("data: ", 1)[1])
    raise AssertionError(response.text)


def test_manual_compression_persists_real_snapshot_without_adding_messages(monkeypatch):
    sources = []
    _provider(monkeypatch, sources)
    with TestClient(create_app()) as client:
        created = _data(client.post(root, json={}), 201)
        url = f"{root}/{created['id']}"
        first = _ask(client, url, "蓝杉预算 180 元。" + "甲" * 140)
        sources.append(first["user_message"]["id"])
        assert first["token_usage"]["total_tokens"] == 24
        compressed = _data(client.post(f"{url}/compress", json={"params": params}))
        report = compressed["report"]
        assert report["source"] == "manual" and report["status"] == "compressed"
        assert params["target_tokens"] < report["before_tokens"] < params["trigger_tokens"]
        assert report["after_tokens"] < params["target_tokens"]
        assert report["usage"]["total_tokens"] == 12
        assert report["comparison"]["before"]["message_ids"][0] == sources[0]
        assert report["comparison"]["after"]["summary_items"][0]["source_message_ids"] == sources
        details = _data(client.get(url))
        assert len(details["messages"]) == 2
        assert details["memory"]["summary"] == compressed["memory"]["summary"]
        assert details["token_usage"] == compressed["token_usage"] == {
            "input_tokens": 29, "output_tokens": 7, "total_tokens": 36, "unknown_runs": 0,
        }

        skipped = _data(client.post(f"{url}/compress", json={"params": params}))["report"]
        assert skipped["status"] == "skipped" and skipped["saved_tokens"] == 0
        assert skipped["usage"]["total_tokens"] == 0
        items = _data(client.get(f"{url}/compression-reports"))
        assert {item["id"]: item for item in items} == {report["id"]: report, skipped["id"]: skipped}
        _data(client.patch(url, json={"archived": True}))
        assert len(_data(client.get(f"{url}/compression-reports"))) == 2
        assert client.post(f"{url}/compress", json={"params": params}).status_code == 409


def test_automatic_report_reuses_saved_answer_and_does_not_double_count(monkeypatch):
    sources = []
    _provider(monkeypatch, sources)
    with TestClient(create_app()) as client:
        session = _data(client.post(root, json={}), 201)
        url = f"{root}/{session['id']}"
        first = _ask(client, url, "蓝杉预算 180 元。" + "甲" * 220)
        sources.append(first["user_message"]["id"])
        second = _ask(client, url, "预算是多少？")
        reports = _data(client.get(f"{url}/compression-reports"))
        assert len(reports) == 1
        report = reports[0]
        assert report["source"] == "automatic" and report["status"] == "compressed"
        assert report["message_id"] == second["message"]["id"]
        assert report["comparison"] == second["message"]["run"]["trace"]["context"]["comparison"]
        assert second["token_usage"]["total_tokens"] == 60
        assert _data(client.get(url))["token_usage"] == second["token_usage"]


def test_failed_manual_report_keeps_history_and_counts_retry_cost(monkeypatch):
    _provider(monkeypatch, [], invalid=True)
    with TestClient(create_app()) as client:
        session = _data(client.post(root, json={}), 201)
        url = f"{root}/{session['id']}"
        _ask(client, url, "甲" * 140)
        before = _data(client.get(url))
        result = _data(client.post(f"{url}/compress", json={"params": params}))
        report = result["report"]
        assert report["status"] == "fallback" and report["saved_tokens"] == 0
        assert report["usage"]["total_tokens"] == 24
        after = _data(client.get(url))
        assert after["messages"] == before["messages"] and after["memory"] == before["memory"]
        assert result["token_usage"]["total_tokens"] == 48


def test_manual_method_switch_preserves_originals_and_keeps_previous_method_on_fallback(monkeypatch):
    sources = []
    _provider(monkeypatch, sources, fact="用户叫林晓")

    async def unavailable(*args):
        raise RuntimeError("本地权重不可用")

    monkeypatch.setattr(llmlingua_history, "compress_history", unavailable)
    with TestClient(create_app()) as client:
        created = _data(client.post(root, json={"compression_method": "full"}), 201)
        url = f"{root}/{created['id']}"
        first = _ask(client, url, "我叫林晓。" + "甲" * 140)
        sources.append(first["user_message"]["id"])
        before = _data(client.get(url))

        result = _data(client.post(f"{url}/compress", json={"params": params, "compression_method": "rolling"}))
        assert result["compression_method"] == "rolling"
        assert result["report"]["method"] == "rolling" and result["report"]["status"] == "compressed"
        after = _data(client.get(url))
        assert after["compression_method"] == "rolling"
        assert after["messages"] == before["messages"]
        assert after["memory"] == result["memory"]

        fallback = _data(client.post(f"{url}/compress", json={"params": params, "compression_method": "llmlingua"}))
        assert fallback["report"]["method"] == "llmlingua" and fallback["report"]["status"] == "fallback"
        assert fallback["compression_method"] == "rolling" and fallback["memory"] == after["memory"]
        current = _data(client.get(url))
        assert current["compression_method"] == "rolling" and current["memory"] == after["memory"]
        assert current["messages"] == before["messages"]

        async def answer_from_memory(messages):
            assert any("用户叫林晓" in message["content"] for message in messages)
            yield model.ModelDelta("你叫林晓。")
            yield model.ModelDelta("", 20, 4)

        monkeypatch.setattr(model, "stream", answer_from_memory)
        assert _ask(client, url, "我是谁？")["message"]["content"] == "你叫林晓。"


def test_usage_retains_known_stage_counts_from_incomplete_turn():
    result = sum_usage([
        {"input_tokens": None, "output_tokens": 5, "total_tokens": None,
         "summary": {"input_tokens": 11, "output_tokens": 1},
         "route": {"input_tokens": 4, "output_tokens": 1}, "answer": {"input_tokens": None}},
        {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
    ])
    assert result == {"input_tokens": 18, "output_tokens": 7, "total_tokens": 25, "unknown_runs": 1}


@pytest.mark.parametrize("method", ["full", "recent", "llmlingua"])
def test_live_methods_manual_automatic_and_switch_preserve_originals(monkeypatch, method):
    _provider(monkeypatch, [])
    calls = []

    async def extract(messages, budget):
        calls.append(messages)
        first = messages[0]
        left, right = (1, 9) if len(first.content) > 20 else (0, len(first.content))
        text = first.content[left:right]
        items = [{"text": text, "source_message_ids": [first.id], "source_start": left, "source_end": right}]
        return CompressionResult(text, items, {"classifier_input_tokens": 30, "retained_spans": 1,
                                               "inference_ms": 2, "called_model": True})

    monkeypatch.setattr(llmlingua_history, "compress_history", extract)
    with TestClient(create_app()) as client:
        created = _data(client.post(root, json={"compression_method": method}), 201)
        url = f"{root}/{created['id']}"
        first = _ask(client, url, "甲蓝杉预算180元。" + "乙" * 140)
        original = first["user_message"]
        result = _data(client.post(f"{url}/compress", json={"params": params}))
        expected = {"full": "skipped", "recent": "truncated", "llmlingua": "compressed"}[method]
        assert result["report"]["status"] == expected
        assert result["report"]["method"] == method
        assert result["report"]["usage"]["total_tokens"] == 0
        _ask(client, url, "丙" * 220)
        done = _ask(client, url, "预算多少？")
        if method == "llmlingua":
            assert len(calls) == 2
            item = done["memory"]["summary_items"][0]
            assert item["source_message_ids"] == [original["id"]]
            assert original["content"][item["source_start"]:item["source_end"]] == item["text"]
            assert item["source_start"] == 1
        saved = _data(client.get(url))
        reports = _data(client.get(f"{url}/compression-reports"))
        assert len(saved["messages"]) == 6
        assert len(reports) == {"full": 1, "recent": 3, "llmlingua": 2}[method]
        for target in ("full", "recent", "rolling", "mem0", "llmlingua"):
            changed = _data(client.patch(url, json={"compression_method": target}))
            assert changed["compression_method"] == target
            assert changed["messages"] == saved["messages"]
        assert _data(client.get(f"{url}/compression-reports")) == reports


def test_llmlingua_unavailable_keeps_memory_and_persists_fallback(monkeypatch):
    _provider(monkeypatch, [])

    async def unavailable(*args):
        raise RuntimeError("本地权重不可用")

    monkeypatch.setattr(llmlingua_history, "compress_history", unavailable)
    with TestClient(create_app()) as client:
        created = _data(client.post(root, json={"compression_method": "llmlingua"}), 201)
        url = f"{root}/{created['id']}"
        _ask(client, url, "蓝杉预算180元" + "甲" * 140)
        before = _data(client.get(url))
        result = _data(client.post(f"{url}/compress", json={"params": params}))
        assert result["report"]["status"] == "fallback"
        after = _data(client.get(url))
        assert after["messages"] == before["messages"]
        assert after["memory"] == before["memory"]
        assert len(_data(client.get(f"{url}/compression-reports"))) == 1
