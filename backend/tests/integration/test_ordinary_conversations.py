"""验证普通会话入口、压缩恢复与隐藏知识库隔离。"""

import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.memory.short_term.history import summary_label
from app.ai.rag.ingestion import parsing
from app.ai.rag.retrieval import qdrant
from app.main import create_app


root = "/api/v1"
reserved_marker = "githubpro:internal:ordinary-conversations:v1"
source = "A 型电池保修期为 12 个月。"


@pytest.fixture
def offline(monkeypatch):
    state = {"calls": [], "answers": [], "embeds": [], "summary": None}
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")
    monkeypatch.setattr(parsing, "token_count", len)

    async def complete(_messages, *, purpose):
        state["calls"].append(purpose)
        if purpose == "route":
            return model.ModelResult('{"route":"knowledge","query":"A 型电池保修期"}')
        if purpose == "citation":
            return model.ModelResult('{"1":[{"number":1,"quote":"保修期为 12 个月"}]}', 80, 8)
        assert purpose == "summary" and state["summary"] is not None
        return model.ModelResult(json.dumps({"items": [state["summary"]]}, ensure_ascii=False), 50, 10)

    async def embed(texts):
        state["embeds"].extend(texts)
        return [[1.0, 0.0, 0.0] for _ in texts]

    async def stream(messages):
        state["answers"].append(messages)
        evidence = source in messages[-1]["content"]
        yield model.ModelDelta("保修 12 个月。[1]" if evidence else "普通聊天已收到。", input_tokens=7, output_tokens=4)

    monkeypatch.setattr(model, "complete", complete)
    monkeypatch.setattr(model, "embed", embed)
    monkeypatch.setattr(model, "stream", stream)
    return state


def _client(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    return TestClient(create_app())


def _database(monkeypatch, tmp_path):
    path = tmp_path / "ordinary.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path.as_posix()}")
    return path


def _data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def _ask(client, conversation, question, **kwargs):
    response = client.post(f"{root}/conversations/{conversation}/ask", json={"question": question, **kwargs})
    assert response.status_code == 200, response.text
    events = []
    for block in response.text.strip().split("\n\n"):
        event, payload = block.split("\n", 1)
        events.append((event.removeprefix("event: "), json.loads(payload.removeprefix("data: "))))
    assert events[-1][0] == "done", response.text
    return events, events[-1][1]


def _document(client, kb):
    response = client.post(f"{root}/knowledge-bases/{kb}/documents",
                           files={"files": ("warranty.txt", source.encode(), "text/plain")})
    item, = _data(response, 201)["items"]
    return item["id"]


def test_empty_install_can_open_and_manage_ordinary_conversations_without_visible_knowledge(monkeypatch, tmp_path):
    database = _database(monkeypatch, tmp_path)
    with _client(monkeypatch) as client:
        assert _data(client.get(f"{root}/conversations")) == []
        assert _data(client.get(f"{root}/conversations?include_knowledge=true")) == []
        assert _data(client.get(f"{root}/knowledge-bases")) == []
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("select id from knowledge_bases").fetchall() == []

        first = _data(client.post(f"{root}/conversations"), 201)
        assert (first["scope"], first["knowledge_base_id"], first["compression_method"]) == ("conversation", None, "rolling")
        assert first["messages"] == []
        second = _data(client.post(f"{root}/conversations", json={"compression_method": "mem0"}), 201)
        assert second["compression_method"] == "mem0"
        assert client.post(f"{root}/conversations", json={"compression_method": "unknown"}).status_code == 422
        assert _data(client.get(f"{root}/knowledge-bases")) == []

        first_id, second_id = first["id"], second["id"]
        changed = _data(client.patch(f"{root}/conversations/{first_id}", json={"title": "旧笔记", "archived": True}))
        assert (changed["title"], changed["archived"], changed["scope"]) == ("旧笔记", True, "conversation")
        assert {item["id"] for item in _data(client.get(f"{root}/conversations"))} == {first_id, second_id}
        assert [item["id"] for item in _data(client.get(f"{root}/conversations?archived=true"))] == [first_id]
        assert [item["id"] for item in _data(client.get(f"{root}/conversations?archived=false"))] == [second_id]
        assert _data(client.get(f"{root}/conversations/{first_id}"))["knowledge_base_id"] is None


def test_ordinary_ask_skips_document_path_even_for_explicit_knowledge_wording(monkeypatch, offline):
    with _client(monkeypatch) as client:
        kb = _data(client.post(f"{root}/knowledge-bases", json={"name": "资料库"}), 201)["id"]
        _document(client, kb)
        linked = _data(client.post(f"{root}/knowledge-bases/{kb}/conversations"), 201)
        ordinary = _data(client.post(f"{root}/conversations"), 201)
        request = "请根据本知识库的文档回答，A 型电池保修期多长？"

        events, done = _ask(client, ordinary["id"], request)
        steps = [item["step"] for kind, item in events if kind == "step"]
        trace = done["message"]["run"]["trace"]
        assert trace["route"]["route"] == "chat"
        assert trace["route"]["reason"] == "ordinary_conversation"
        assert trace["route"]["model"] is None
        assert "rewrite" not in steps and "retrieve" not in steps
        assert "rewrite" not in trace and "retrieve" not in trace
        assert done["message"]["content"] == "普通聊天已收到。"
        assert done["message"]["citations"] == []
        assert offline["calls"] == []
        assert offline["embeds"] == [source]
        assert offline["answers"][-1][-1]["content"] == request

        _, answer = _ask(client, linked["id"], request)
        linked_trace = answer["message"]["run"]["trace"]
        assert linked_trace["route"]["route"] == "knowledge"
        assert linked_trace["retrieve"]["chunks"][0]["text"] == source
        assert answer["message"]["citations"][0]["text"] == source
        assert offline["calls"] == ["route", "citation"]
        assert offline["embeds"] == [source, request]
        assert [row["id"] for row in _data(client.get(f"{root}/conversations"))] == [ordinary["id"]]
        assert [row["id"] for row in _data(client.get(f"{root}/knowledge-bases/{kb}/conversations"))] == [linked["id"]]
        assert (linked["scope"], linked["knowledge_base_id"]) == ("knowledge", kb)


def test_ordinary_compression_sources_and_comparison_survive_archive_and_reopen(monkeypatch, tmp_path, offline):
    _database(monkeypatch, tmp_path)
    params = {"trigger_tokens": 200, "target_tokens": 100, "keep_turns": 1}
    oldest = "活动代号是蓝杉。" + "甲" * 200
    summary = "活动代号是蓝杉。"
    with _client(monkeypatch) as client:
        conversation = _data(client.post(f"{root}/conversations"), 201)
        session = conversation["id"]
        url = f"{root}/conversations/{session}"
        _, first = _ask(client, session, oldest, params=params)
        offline["summary"] = {"text": summary, "source_message_ids": [first["user_message"]["id"]]}
        _, compressed = _ask(client, session, "活动代号呢？", params=params)
        assert compressed["memory"]["summary_items"] == [offline["summary"]]
        trace = compressed["message"]["run"]["trace"]["context"]
        comparison = trace["comparison"]
        assert comparison["before"]["message_ids"] == [first["user_message"]["id"], first["message"]["id"]]
        assert comparison["after"]["summary_items"] == [offline["summary"]]
        assert comparison["after"]["summary"] == summary
        assert _data(client.patch(url, json={"archived": True}))["archived"]
        blocked = client.post(f"{url}/ask", json={"question": "归档时不应回答"})
        assert blocked.status_code == 409, blocked.text

    with _client(monkeypatch) as client:
        reopened = _data(client.get(url))
        assert reopened["archived"]
        assert reopened["scope"] == "conversation" and reopened["knowledge_base_id"] is None
        assert reopened["memory"]["summary_items"] == [offline["summary"]]
        assert reopened["messages"][0]["content"] == oldest
        assert reopened["messages"][-1]["run"]["trace"]["context"]["comparison"] == comparison
        assert not _data(client.patch(url, json={"archived": False}))["archived"]
        _, continued = _ask(client, session, "重开后活动代号呢？", params=params)
        assert continued["memory"]["summary_items"] == [offline["summary"]]
        assert offline["answers"][-1][1] == {"role": "user", "content": summary_label + summary}
        assert offline["calls"] == ["summary"]
        assert offline["embeds"] == []


def test_public_knowledge_routes_cannot_read_or_mutate_hidden_storage(monkeypatch, tmp_path, offline):
    database = _database(monkeypatch, tmp_path)
    with _client(monkeypatch) as client:
        _data(client.post(f"{root}/conversations"), 201)
        normal = _data(client.post(f"{root}/knowledge-bases", json={"name": "普通会话"}), 201)
        hidden = f"{root}/knowledge-bases/0"
        assert [item["id"] for item in _data(client.get(f"{root}/knowledge-bases"))] == [normal["id"]]
        assert client.get(f"{hidden}/conversations").status_code == 404
        assert client.post(f"{hidden}/conversations").status_code == 404
        assert client.get(f"{hidden}/documents").status_code == 404
        assert client.post(f"{hidden}/documents", files={"files": ("hidden.txt", b"probe")}).status_code == 404
        assert client.patch(hidden, json={"name": "不能改名", "archived": True}).status_code == 404
        forged = client.post(f"{root}/knowledge-bases", json={"name": "伪造", "description": reserved_marker})
        assert 400 <= forged.status_code < 500
        forged = client.patch(f"{root}/knowledge-bases/{normal['id']}", json={"description": reserved_marker})
        assert 400 <= forged.status_code < 500

        doc = _document(client, normal["id"])
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("update documents set kb_id = 0 where id = ?", (doc,))
            connection.commit()
        file_url = f"{root}/documents/{doc}"
        assert client.get(file_url).status_code == 404
        assert client.post(f"{file_url}/replace", files={"file": ("replacement.txt", b"changed")}).status_code == 404
        assert client.post(f"{file_url}/retry").status_code == 404
        assert client.delete(file_url).status_code == 404
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("select is_deleted from documents where id = ?", (doc,)).fetchone() == (0,)


def test_existing_public_knowledge_base_at_zero_is_not_reclassified_or_rewritten(monkeypatch, tmp_path):
    database = _database(monkeypatch, tmp_path)
    with _client(monkeypatch) as client:
        with closing(sqlite3.connect(database)) as connection:
            connection.execute(
                "insert into knowledge_bases (id, name, description, archived, created_at, updated_at) "
                "values (0, '普通会话', '已有业务数据', 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
            connection.commit()

        assert _data(client.get(f"{root}/conversations")) == []
        refused = client.post(f"{root}/conversations")
        assert refused.status_code == 409, refused.text
        public = _data(client.get(f"{root}/knowledge-bases"))
        assert [(row["id"], row["name"], row["description"]) for row in public] == [(0, "普通会话", "已有业务数据")]
        bound = _data(client.post(f"{root}/knowledge-bases/0/conversations"), 201)
        assert (bound["scope"], bound["knowledge_base_id"]) == ("knowledge", 0)
        assert _data(client.get(f"{root}/knowledge-bases/0/documents")) == []
        assert _data(client.get(f"{root}/conversations")) == []
        mixed, = _data(client.get(f"{root}/conversations?include_knowledge=true"))
        assert (mixed["id"], mixed["scope"], mixed["knowledge_base_id"]) == (bound["id"], "knowledge", 0)


def test_unified_list_orders_both_scopes_and_filters_only_archived_sessions(monkeypatch, tmp_path):
    database = _database(monkeypatch, tmp_path)
    url = f"{root}/conversations"
    with _client(monkeypatch) as client:
        active_kb = _data(client.post(f"{root}/knowledge-bases", json={"name": "资料库"}), 201)["id"]
        archived_kb = _data(client.post(f"{root}/knowledge-bases", json={"name": "待归档库"}), 201)["id"]
        deleted_kb = _data(client.post(f"{root}/knowledge-bases", json={"name": "软删除库"}), 201)["id"]

        def create(kb_id=None):
            path = url if kb_id is None else f"{root}/knowledge-bases/{kb_id}/conversations"
            return _data(client.post(path), 201)["id"]

        ordinary = create()
        ordinary_archived = create()
        knowledge = create(active_kb)
        knowledge_in_archived_library = create(archived_kb)
        knowledge_archived = create(active_kb)
        in_deleted_library = create(deleted_kb)
        deleted = create()
        _data(client.patch(f"{url}/{ordinary_archived}", json={"archived": True}))
        _data(client.patch(f"{url}/{knowledge_archived}", json={"archived": True}))
        _data(client.patch(f"{root}/knowledge-bases/{archived_kb}", json={"archived": True}))

        with closing(sqlite3.connect(database)) as connection:
            connection.executemany("update conversations set activity_at = ? where id = ?", [
                ("2026-11-28 04:00:00", ordinary),
                ("2026-11-28 03:00:00", knowledge),
                ("2026-11-28 03:00:00", knowledge_in_archived_library),
                ("2026-11-28 02:00:00", ordinary_archived),
                ("2026-11-28 01:00:00", knowledge_archived),
                ("2026-11-28 05:00:00", in_deleted_library),
                ("2026-11-28 05:00:00", deleted),
            ])
            connection.execute("update knowledge_bases set is_deleted = 1 where id = ?", (deleted_kb,))
            connection.execute("update conversations set is_deleted = 1 where id = ?", (deleted,))
            connection.commit()

        rows = _data(client.get(url, params={"include_knowledge": "true"}))
        assert [(item["id"], item["scope"], item["knowledge_base_id"]) for item in rows] == [
            (in_deleted_library, "knowledge", deleted_kb),
            (ordinary, "conversation", None),
            (knowledge_in_archived_library, "knowledge", archived_kb),
            (knowledge, "knowledge", active_kb),
            (ordinary_archived, "conversation", None),
            (knowledge_archived, "knowledge", active_kb),
        ]
        active = _data(client.get(url, params={"include_knowledge": "true", "archived": "false"}))
        assert [item["id"] for item in active] == [
            in_deleted_library, ordinary, knowledge_in_archived_library, knowledge,
        ]
        archived = _data(client.get(url, params={"include_knowledge": "true", "archived": "true"}))
        assert [item["id"] for item in archived] == [ordinary_archived, knowledge_archived]
        default = _data(client.get(url))
        assert [item["id"] for item in default] == [ordinary, ordinary_archived]
        assert _data(client.get(url, params={"include_knowledge": "false"})) == default
