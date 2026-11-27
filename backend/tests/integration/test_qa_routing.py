"""通过问答接口验证聊天路由、检索路由及其持久化结果。"""

import json

import pytest
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.rag.ingestion import parsing
from app.ai.rag.retrieval import qdrant
from app.core.exceptions.errors import BusinessError
from app.main import create_app


root = "/api/v1"
source = "A 型电池的保修期为 12 个月。"
direct_answer = "你好，我可以和你聊天，也可以回答知识库的问题。"
knowledge_answer = "A 型电池保修 12 个月。[1]"


@pytest.fixture
def workbench(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(parsing, "token_count", len)
    state = {
        "decision": '{"route":"knowledge","query":"A 型电池保修多久？"}',
        "classification": [],
        "embedding": [],
        "answers": [],
    }

    async def complete(messages, *, purpose):
        assert purpose == "route"
        state["classification"].append(messages)
        decision = state["decision"]
        if isinstance(decision, BusinessError):
            raise decision
        return model.ModelResult(decision)

    async def embed(texts):
        state["embedding"].extend(texts)
        return [[1.0, 0.0, 0.0] for _ in texts]

    async def stream(messages):
        state["answers"].append(messages)
        question = messages[-1]["content"]
        yield model.ModelDelta(knowledge_answer if source in question else direct_answer)

    monkeypatch.setattr(model, "complete", complete)
    monkeypatch.setattr(model, "embed", embed)
    monkeypatch.setattr(model, "stream", stream)

    with TestClient(create_app()) as client:
        response = client.post(f"{root}/knowledge-bases", json={"name": "问答路由测试"})
        assert response.status_code == 201, response.text
        kb_id = response.json()["data"]["id"]
        response = client.post(f"{root}/knowledge-bases/{kb_id}/conversations", json={})
        assert response.status_code == 201, response.text
        yield client, kb_id, response.json()["data"]["id"], state


def _index_document(client, kb_id):
    url = f"{root}/knowledge-bases/{kb_id}/documents"
    response = client.post(url, files={"files": ("warranty.txt", source.encode(), "text/plain")})
    assert response.status_code == 201, response.text
    items = client.get(url).json()["data"]
    assert items[0]["status"] == "ready", items[0]


def _ask(client, conversation_id, question, *, params=None):
    payload = {"question": question}
    if params is not None:
        payload["params"] = params
    response = client.post(f"{root}/conversations/{conversation_id}/ask", json=payload)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for record in response.text.strip().split("\n\n"):
        event, data = record.split("\n", 1)
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    assert events[-1][0] == "done", response.text
    return events


def _step(events, name):
    steps = [data for event, data in events if event == "step" and data["step"] == name]
    assert steps, f"问答流缺少 {name} 步骤"
    return steps[-1]


def _saved_answer(client, conversation_id):
    response = client.get(f"{root}/conversations/{conversation_id}")
    assert response.status_code == 200, response.text
    return response.json()["data"]["messages"][-1]


@pytest.mark.parametrize("with_documents", [False, True])
def test_greeting_streams_and_persists_without_retrieval(workbench, with_documents):
    client, kb_id, conversation_id, state = workbench
    if with_documents:
        _index_document(client, kb_id)
    events = _ask(client, conversation_id, "你好！")
    route = _step(events, "route")
    assert route["status"] == "done"
    assert route["route"] == "chat"
    assert "".join(data["text"] for event, data in events if event == "delta") == direct_answer
    assert state["classification"] == []
    assert state["embedding"] == ([source] if with_documents else [])
    saved = _saved_answer(client, conversation_id)
    assert saved["content"] == direct_answer
    assert saved["citations"] == []
    assert saved["run"]["trace"]["route"]["route"] == "chat"


def test_explicit_knowledge_request_without_documents_explains_missing_material(workbench):
    client, _, conversation_id, state = workbench
    events = _ask(client, conversation_id, "请根据本知识库的文档回答：开放时间是什么？")
    assert _step(events, "route")["route"] == "knowledge"
    retrieve = _step(events, "retrieve")
    assert retrieve["status"] == "skipped"
    assert retrieve["chunks"] == []
    saved = _saved_answer(client, conversation_id)
    assert "知识库" in saved["content"]
    assert any(word in saved["content"] for word in ("资料", "文档"))
    assert saved["citations"] == []
    assert state["classification"] == []
    assert state["embedding"] == []
    assert state["answers"] == []


def test_with_documents_router_keeps_chat_out_of_retrieval(workbench):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id)
    state["decision"] = '{"route":"chat"}'
    events = _ask(client, conversation_id, "聊个轻松的话题吧。")
    assert _step(events, "route")["route"] == "chat"
    assert events[-1][1]["message"]["content"] == direct_answer
    assert len(state["classification"]) == 1
    assert state["embedding"] == [source]


def test_knowledge_route_retrieves_and_respects_rewrite_setting(workbench):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id)
    decision = state["decision"]
    state["decision"] = '{"route":"chat"}'
    introduction = "我们接下来聊聊 A 型电池。"
    _ask(client, conversation_id, introduction)
    state["decision"] = decision

    events = _ask(client, conversation_id, "它保修多久？")
    assert _step(events, "route")["route"] == "knowledge"
    assert state["embedding"] == [source, "A 型电池保修多久？"]
    assert any(message["content"] == introduction for message in state["classification"][-1])
    saved = _saved_answer(client, conversation_id)
    assert saved["content"] == knowledge_answer
    assert saved["citations"][0]["text"] == source
    trace = saved["run"]["trace"]
    assert trace["route"]["route"] == "knowledge"
    chunk, = trace["retrieve"]["chunks"]
    assert chunk["text"] == source
    assert chunk["score"] == pytest.approx(1)
    assert chunk["cited"] is True
    assert chunk["chunk_index"] == 0
    assert chunk["version_number"] == 1

    raw = "那质保期呢？"
    events = _ask(client, conversation_id, raw, params={"rewrite": False})
    assert _step(events, "route")["route"] == "knowledge"
    assert state["embedding"][-1] == raw
    assert len(state["classification"]) == 3
    assert any("它保修多久？" in message["content"] for message in state["classification"][-1])


@pytest.mark.parametrize("decision", ["invalid json", BusinessError(502, "模型暂时不可用")])
def test_routing_failures_keep_using_knowledge(workbench, decision):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id)
    state["decision"] = decision
    question = "A 型电池的保修期有多长？"
    events = _ask(client, conversation_id, question)
    assert _step(events, "route")["status"] == "fallback"
    assert _step(events, "route")["route"] == "knowledge"
    assert state["embedding"] == [source, question]
    assert events[-1][1]["message"]["content"] == knowledge_answer
