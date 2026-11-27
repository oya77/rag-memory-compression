"""核对实验使用的真实输入、固定样例和会话隔离。"""

import json
from collections import Counter
from types import SimpleNamespace

from fastapi.testclient import TestClient
from openai.resources.embeddings import Embeddings
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.memory.long_term import llmlingua_adapter, mem0_store
from app.ai.rag.retrieval import qdrant
from app.core.exceptions.errors import BusinessError
from app.main import create_app
from scripts.evals.dataset import Turn, expand, load_golden

root = "/api/v1"
experiment_url = f"{root}/memory-experiments/run"


def _message_keys(inputs):
    return Counter(json.dumps(messages, ensure_ascii=False, sort_keys=True) for messages in inputs)


def test_experiment_uses_five_actual_inputs_without_writing_source_conversation(monkeypatch, tmp_path):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")
    monkeypatch.setenv("RAG_DATA_DIR", str(tmp_path / "app-data"))
    monkeypatch.setenv("MEM0_DIR", str(tmp_path / "sdk"))
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    monkeypatch.setenv("RAG_EMBEDDING_DIMENSIONS", "2")
    streamed = []
    summary_calls = []
    source_ids = []
    question = "这个项目的代号是什么？"
    summary = "项目代号是青岚。"
    reply = "代号：青岚"

    async def stream(messages):
        if messages[-1]["content"] == question:
            streamed.append(messages)
        yield model.ModelDelta(reply)
        yield model.ModelDelta("", 120, 12)

    async def complete(messages, *, purpose):
        assert purpose == "summary"
        summary_calls.append(messages)
        text = json.dumps({"items": [{"text": summary, "source_message_ids": source_ids}]}, ensure_ascii=False)
        return model.ModelResult(text, 70, 7)

    def embed(_client, *, input, dimensions, **kwargs):
        assert dimensions == 2
        return SimpleNamespace(data=[SimpleNamespace(embedding=[1.0, 0.0]) for _ in input])

    async def lingua(old, budget):
        assert [message.id for message in old][0] == source_ids[0]
        assert budget > len(summary)
        return llmlingua_adapter.CompressionResult(summary, [{"text": summary, "source_message_ids": source_ids}],
                                                   {"called_model": True, "inference_ms": 4})

    def fail_persistent_store():
        raise AssertionError("实验不得读取或写入普通 Mem0 索引")

    monkeypatch.setattr(model, "stream", stream)
    monkeypatch.setattr(model, "complete", complete)
    monkeypatch.setattr(Embeddings, "create", embed)
    monkeypatch.setattr(llmlingua_adapter, "compress_history", lingua)
    monkeypatch.setattr(mem0_store, "_get_memory", fail_persistent_store)

    with TestClient(create_app()) as client:
        kb = client.post(f"{root}/knowledge-bases", json={"name": "独立实验"}).json()["data"]
        session = client.post(f"{root}/knowledge-bases/{kb['id']}/conversations", json={}).json()["data"]
        url = f"{root}/conversations/{session['id']}"
        for text in (summary + "甲" * 210, "这是共同保留的近期原话。"):
            assert "event: done" in client.post(f"{url}/ask", json={"question": text}).text
        before = client.get(url).json()["data"]
        original = [{key: item[key] for key in ("id", "role", "content")} for item in before["messages"]]
        source_ids.append(original[0]["id"])

        request = {"source": "conversation", "conversation_id": session["id"], "question": question,
                   "trigger_tokens": 200, "target_tokens": 100, "keep_turns": 1}
        response = client.post(experiment_url, json=request)
        assert response.status_code == 200, response.text
        result = response.json()["data"]
        assert client.get(url).json()["data"] == before
    assert not (tmp_path / "app-data" / "mem0" / "history.db").exists()
    assert len(summary_calls) == 2
    assert result["history_messages"] == original
    assert result["retained_message_ids"] == [item["id"] for item in original[-2:]]
    assert result["should_compress"]
    variants = result["results"]
    assert [item["method"] for item in variants] == ["full", "recent", "rolling", "mem0", "llmlingua"]
    assert _message_keys(item["messages"] for item in variants) == _message_keys(streamed)
    for item in variants:
        assert item["status"] == "done", item
        assert item["answer"] == reply
        assert item["messages"][-1] == {"role": "user", "content": question}
        assert item["check"]["status"] == "not_applicable"
        assert item["usage"]["answer"] == {"input_tokens": 120, "output_tokens": 12}
        assert item["timing"]["first_delta_ms"] >= item["timing"]["prepare_ms"]
    for item in variants[1:]:
        assert item["retained_message_ids"] == result["retained_message_ids"]
        assert item["history_tokens"] <= request["target_tokens"]
    for item in variants[2:]:
        assert item["compression_status"] == "compressed"
        assert item["summary_items"][0]["source_message_ids"] == source_ids
    assert variants[3]["compression_metrics"]["recalled"] == 1


def test_demo_snapshot_matches_frozen_fixture_and_only_exact_question_is_scored(monkeypatch):
    golden, _ = load_golden()
    case = next(item for item in golden.cases if item.id == "budget_changes")
    index = next(index for index, turn in enumerate(case.turns)
                 if isinstance(turn, Turn) and turn.check and turn.check.id == "corrected")
    checkpoint = case.turns[index]
    history = expand(case.turns[:index], golden.padding_text)
    expected = [
        {"id": index + 1, "role": role, "content": text}
        for index, (role, text) in enumerate(
            item for turn in history for item in (("user", turn.user), ("assistant", turn.assistant))
        )
    ]

    async def stream(_messages):
        yield model.ModelDelta(checkpoint.assistant)

    async def unavailable(*args):
        raise BusinessError(503, "未安装可选模型")

    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "stream", stream)
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(llmlingua_adapter, "compress_history", unavailable)
    with TestClient(create_app()) as client:
        run = client.post(experiment_url, json={"methods": ["full", "llmlingua"]}).json()["data"]
        assert run["history_messages"] == expected
        assert run["question"] == checkpoint.user
        full, lingua = run["results"]
        assert full["check"]["status"] == "pass"
        assert full["usage"]["input_tokens"] is None
        assert lingua["status"] == "unavailable"
        custom = client.post(experiment_url, json={"methods": ["full"], "question": "请说明会议地点。"})
        assert custom.json()["data"]["results"][0]["check"]["status"] == "not_applicable"
        assert client.post(experiment_url, json={"trigger_tokens": 200, "target_tokens": 200}).status_code == 422


def test_below_threshold_skips_all_compressors_and_still_answers(monkeypatch):
    async def stream(_messages):
        yield model.ModelDelta("已确认")

    async def no_compression(*args, **kwargs):
        raise AssertionError("低于阈值不应请求压缩模型")

    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "stream", stream)
    monkeypatch.setattr(model, "complete", no_compression)
    monkeypatch.setattr(llmlingua_adapter, "compress_history", no_compression)
    with TestClient(create_app()) as client:
        kb = client.post(f"{root}/knowledge-bases", json={"name": "未触发对照"}).json()["data"]
        session = client.post(f"{root}/knowledge-bases/{kb['id']}/conversations", json={}).json()["data"]
        result = client.post(experiment_url, json={"source": "conversation", "conversation_id": session["id"],
                                                   "question": "能继续吗？"}).json()["data"]
    assert not result["should_compress"]
    assert all(item["status"] == "done" and item["compression_status"] == "skipped" for item in result["results"])
