"""通过问答接口验证聊天路由、检索路由及其持久化结果。"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.rag.ingestion import parsing
from app.ai.rag.retrieval import qdrant
from app.core.database.session import get_session_factory
from app.core.exceptions.errors import BusinessError
from app.main import create_app
from app.modules.knowledge import service as knowledge
from app.modules.knowledge.schemas import KnowledgeBasePatch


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
        "embedding_batches": [],
        "vectors": {},
        "answers": [],
    }

    async def complete(messages, *, purpose):
        if purpose == "followup":
            state["followup_context"] = json.loads(messages[-1]["content"])
            return model.ModelResult(json.dumps(state["followups"], ensure_ascii=False))
        if purpose == "rerank":
            rank = state.get("rerank")
            return model.ModelResult(json.dumps(rank(json.loads(messages[-1]["content"]))) if rank else "{}")
        if purpose == "citation":
            return model.ModelResult("{}")
        assert purpose == "route"
        state["classification"].append(messages)
        decision = state["decision"]
        if isinstance(decision, BusinessError):
            raise decision
        return model.ModelResult(decision)

    async def embed(texts):
        state["embedding"].extend(texts)
        state["embedding_batches"].append(list(texts))
        if before_embedding := state.get("before_embedding"):
            await before_embedding(texts)
        return [state["vectors"].get(text, [1.0, 0.0, 0.0]) for text in texts]

    async def stream(messages):
        state["answers"].append(messages)
        question = messages[-1]["content"]
        yield model.ModelDelta(state.get("answer") or (knowledge_answer if source in question else direct_answer))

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


def _index_document(client, kb_id, *, name="warranty.txt", text=source):
    url = f"{root}/knowledge-bases/{kb_id}/documents"
    response = client.post(url, files={"files": (name, text.encode(), "text/plain")})
    assert response.status_code == 201, response.text
    items = client.get(url).json()["data"]
    item = next(item for item in items if item["filename"] == name)
    assert item["status"] == "ready", item
    return item


@pytest.mark.parametrize("question,route", [
    ("只回忆我们这条对话最初确定的活动，代号和预算是多少？", "chat"),
    ("仅根据我们的聊天记录回忆预算。", "chat"),
    ("只回忆我们的对话，并根据资料核对电池保修。", "knowledge"),
])
def test_explicit_conversation_recall_keeps_selected_library_from_overriding_intent(workbench, question, route):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id)
    state["embedding"].clear()
    result = _ask(client, conversation_id, question)
    assert result[-1][1]["message"]["run"]["trace"]["route"]["route"] == route
    assert bool(state["classification"]) == (route == "knowledge")
    assert bool(state["embedding"]) == (route == "knowledge")


def _create_library(client, name):
    response = client.post(f"{root}/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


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


def test_followups_use_latest_turn_and_selected_documents(workbench):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id, name="电池保修.md")
    other = _create_library(client, "其他资料")
    _index_document(client, other, name="无关手册.md")
    question = "A 型电池保修多久？"
    first = _ask(client, conversation_id, question)[-1][1]["message"]
    second = _ask(client, conversation_id, "外壳破损的情况呢？")[-1][1]["message"]
    state["followups"] = [question, "申请保修需要准备什么？", "申请保修需要准备什么?", "保修申请在哪里提交？"]

    url = f"{root}/conversations/{conversation_id}/followups"
    assert client.get(f"{url}/{first['id']}").json()["data"] == []
    assert "followup_context" not in state
    response = client.get(f"{url}/{second['id']}")
    assert response.status_code == 200
    assert response.json()["data"] == ["申请保修需要准备什么？", "保修申请在哪里提交？"]
    assert state["followup_context"]["messages"][-2:] == [
        {"role": "user", "content": "外壳破损的情况呢？"},
        {"role": "assistant", "content": second["content"]},
    ]
    assert state["followup_context"]["knowledge_bases"] == [
        {"name": "问答路由测试", "documents": ["电池保修.md"]},
    ]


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
    question = "请查知识库，A 型电池的保修期有多长？"
    events = _ask(client, conversation_id, question)
    assert _step(events, "route")["status"] == "fallback"
    assert _step(events, "route")["route"] == "knowledge"
    assert state["embedding"] == [source, question]
    assert events[-1][1]["message"]["content"] == knowledge_answer


def test_routing_failure_keeps_writing_out_of_retrieval_even_after_cited_answer(workbench):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id)
    first = _ask(client, conversation_id, "请查知识库中的电池保修。")
    assert first[-1][1]["message"]["citations"]
    state["decision"] = "invalid json"

    events = _ask(client, conversation_id, "那帮我写一首关于电池的小诗吧。")

    route = _step(events, "route")
    assert route["status"] == "fallback"
    assert route["route"] == "chat"
    assert all(data.get("step") != "retrieve" for event, data in events if event == "step")
    assert state["embedding"] == [source, "请查知识库中的电池保修。"]
    assert events[-1][1]["message"]["citations"] == []


def test_routing_failure_on_cited_factual_followup_uses_original_question(workbench):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id)
    _ask(client, conversation_id, "请查知识库中的电池保修。")
    state["decision"] = BusinessError(502, "模型暂时不可用")
    question = "那保修还有哪些条件？"

    events = _ask(client, conversation_id, question)

    assert _step(events, "route")["route"] == "knowledge"
    assert _step(events, "route")["reason"] == "cited_followup"
    assert _step(events, "retrieve")["query"] == question
    assert state["embedding_batches"][-1] == [question]


def test_multilibrary_retrieval_globally_ranks_only_selected_current_versions(workbench):
    client, first, _, state = workbench
    second = _create_library(client, "另一份保修资料")
    outside = _create_library(client, "未选知识库")
    second_source = "B 型电池的保修期为 24 个月。"
    outside_source = "未选知识库的保修期为 48 个月。"
    low_source = "保修只能通过客服登记。"
    state["vectors"] = {
        source: [0.8, 0.6, 0.0],
        second_source: [0.96, 0.28, 0.0],
        outside_source: [1.0, 0.0, 0.0],
        low_source: [0.0, 1.0, 0.0],
    }
    first_doc = _index_document(client, first)
    _index_document(client, first, name="other.txt", text=low_source)
    second_doc = _index_document(client, second, name="warranty-b.txt", text=second_source)
    _index_document(client, outside, name="outside.txt", text=outside_source)
    response = client.post(f"{root}/conversations", json={"knowledge_base_ids": [first, second]})
    assert response.status_code == 201, response.text
    conversation_id = response.json()["data"]["id"]
    question = "两份资料各自写的保修期是多少？"
    state["answer"] = "B 型电池保修 24 个月。[1] A 型电池保修 12 个月。[2]"

    events = _ask(client, conversation_id, question, params={"top_k": 2})
    retrieve = _step(events, "retrieve")
    assert _step(events, "route")["knowledge_base_ids"] == [first, second]
    assert retrieve["knowledge_base_ids"] == [first, second]
    assert [chunk["text"] for chunk in retrieve["chunks"]] == [second_source, source]
    assert state["embedding_batches"][4:] == [[question]]
    route_input = json.loads(state["classification"][-1][-1]["content"])
    assert route_input["knowledge_bases"] == [
        {"id": first, "name": "问答路由测试"}, {"id": second, "name": "另一份保修资料"},
    ]
    answer_input = json.loads(state["answers"][-1][-1]["content"])
    assert [item["knowledge_base_name"] for item in answer_input["evidence"]] == ["另一份保修资料", "问答路由测试"]
    saved = _saved_answer(client, conversation_id)
    assert [(citation["knowledge_base_id"], citation["knowledge_base_name"], citation["version_id"])
            for citation in saved["citations"]] == [
        (second, "另一份保修资料", second_doc["current_version"]["id"]),
        (first, "问答路由测试", first_doc["current_version"]["id"]),
    ]
    assert outside_source not in [item["text"] for item in answer_input["evidence"]]

    followup_question = "再核对一下 A 型电池的保修期。"

    async def archive_during_embedding(texts):
        if texts == [followup_question]:
            async with get_session_factory()() as db:
                await knowledge.update_knowledge_base(db, second, KnowledgeBasePatch(archived=True))

    state["before_embedding"] = archive_during_embedding
    state["answer"] = knowledge_answer
    followup = _ask(client, conversation_id, followup_question, params={"top_k": 1, "rewrite": False})
    assert _step(followup, "route")["knowledge_base_ids"] == [first, second]
    assert _step(followup, "retrieve")["knowledge_base_ids"] == [first]
    assert [chunk["text"] for chunk in _step(followup, "retrieve")["chunks"]] == [source]

    replacement = client.post(f"{root}/documents/{first_doc['id']}/replace", files={
        "file": ("warranty.txt", "A 型电池的保修期更新为 18 个月。".encode(), "text/plain"),
    })
    assert replacement.status_code in (200, 201, 202), replacement.text
    rows = client.get(f"{root}/conversations/{conversation_id}").json()["data"]["messages"]
    assert [(citation["knowledge_base_id"], citation["status"]) for citation in rows[1]["citations"]] == [
        (second, "current"), (first, "old"),
    ]


def test_scoped_qdrant_deduplicates_text_and_fills_the_global_limit(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))

    async def run():
        try:
            await qdrant.upsert_chunks(1, 11, [{"text": "共同保修条款"}], [[1.0, 0.0, 0.0]])
            await qdrant.upsert_chunks(2, 22, [{"text": "共同保修条款"}, {"text": "第二库不同条款"}],
                                       [[0.96, 0.28, 0.0], [0.8, 0.6, 0.0]])
            await qdrant.upsert_chunks(2, 11, [{"text": "库号和版本错配"}], [[1.0, 0.0, 0.0]])
            await qdrant.upsert_chunks(3, 22, [{"text": "无关知识库"}], [[1.0, 0.0, 0.0]])
            return await qdrant.search_scoped_chunks({1: [11], 2: [22]}, [1.0, 0.0, 0.0], 2)
        finally:
            await qdrant.close_qdrant()

    chunks = asyncio.run(run())
    assert [(item["kb_id"], item["version_id"], item["text"]) for item in chunks] == [
        (1, 11, "共同保修条款"), (2, 22, "第二库不同条款"),
    ]


def test_reranks_before_sending_three_sources_to_answer(workbench):
    client, kb_id, conversation_id, state = workbench
    correct = "基藏期刊在三楼窗口索取，需要出示实体读者证。"
    misleading = [
        "近代文献可在一楼窗口索取，需换牌。",
        "闭架图书可在一楼窗口索取，需先提交索书单。",
        "家谱可在二楼窗口索取，预约时出示成人读者证。",
    ]
    misleading.extend(f"阅览区第 {index} 窗口办理图书预约。" for index in range(21))
    state["vectors"][correct] = [0.6, 0.8, 0.0]
    doc = _index_document(client, kb_id, name="基藏报刊.txt", text=correct)
    for index, text in enumerate(misleading):
        _index_document(client, kb_id, name=f"阅览须知{index}.txt", text=text)

    def rank(payload):
        correct_id = next(item["id"] for item in payload["candidates"] if item["text"] == correct)
        assert "期刊" in payload["question"]
        return {"ids": [correct_id]}

    state["rerank"] = rank
    state["answer"] = "请到三楼窗口，带实体读者证。[1]"
    events = _ask(client, conversation_id, "往年的期刊要去哪儿取，需要什么证件？")
    retrieve = _step(events, "retrieve")
    answer_input = json.loads(state["answers"][-1][-1]["content"])
    assert retrieve["top_k"] == 3
    assert retrieve["candidate_counts"]["bm25"] > 0
    assert retrieve["candidate_counts"]["vector"] == 24
    assert retrieve["candidate_counts"]["merged"] > 24
    assert retrieve["rerank"]["status"] == "done"
    assert len(answer_input["evidence"]) == 3
    assert retrieve["chunks"][0]["document_id"] == doc["id"]
    assert _saved_answer(client, conversation_id)["citations"][0]["text"] == correct


def test_public_rule_does_not_confirm_live_account_status(workbench):
    client, kb_id, conversation_id, state = workbench
    _index_document(client, kb_id, text="完成开通操作后次日可以使用。")
    state["decision"] = '{"route":"knowledge","live_status":"account"}'
    question = "我昨天办过了。你能查到我的账户现在已经开通了吗？"
    events = _ask(client, conversation_id, question)
    assert _step(events, "retrieve")["status"] == "skipped"
    assert _step(events, "retrieve")["top_k"] == 3
    assert "无法查询你当前的账户状态" in _saved_answer(client, conversation_id)["content"]
    assert _saved_answer(client, conversation_id)["citations"] == []
    assert state["answers"] == []


def test_conditional_release_rule_still_retrieves_after_false_live_tag(workbench):
    client, kb_id, conversation_id, state = workbench
    text = "预约时段开始后超过十五分钟未签到，座位会释放。"
    _index_document(client, kb_id, text=text)
    state["decision"] = '{"route":"knowledge","live_status":"availability"}'
    state["answer"] = "超过十五分钟未签到，座位会释放。[1]"
    events = _ask(client, conversation_id, "预约两点的座位，我两点二十到还能坐原位吗？")
    assert _step(events, "retrieve")["status"] == "done"
    assert _saved_answer(client, conversation_id)["citations"][0]["text"] == text
