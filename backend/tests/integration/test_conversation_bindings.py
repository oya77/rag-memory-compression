"""核对多库会话兼容性与策略切换的持久化边界。"""

import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.memory.long_term import mem0_store
from app.ai.rag.retrieval import qdrant
from app.core.database.session import get_session_factory
from app.core.exceptions.errors import BusinessError
from app.main import create_app
from app.modules.conversation import service

root = "/api/v1"
conversations = f"{root}/conversations"


def _client(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    return TestClient(create_app())


def _database(monkeypatch, tmp_path):
    path = tmp_path / "bindings.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path.as_posix()}")
    return path


def _data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def _library(client, name):
    return _data(client.post(f"{root}/knowledge-bases", json={"name": name}), 201)["id"]


def test_multi_library_create_list_and_archived_or_removed_scope(monkeypatch, tmp_path):
    _database(monkeypatch, tmp_path)
    with _client(monkeypatch) as client:
        first, second = [_library(client, name) for name in ("甲库", "乙库")]
        ordinary = _data(client.post(conversations), 201)
        assert ordinary["knowledge_base_ids"] == [] and ordinary["knowledge_base_id"] is None
        legacy = _data(client.post(f"{root}/knowledge-bases/{first}/conversations"), 201)
        assert (legacy["knowledge_base_id"], legacy["knowledge_base_ids"]) == (first, [first])
        for invalid in ([], None, [first, first], [True], [str(first)], [-1]):
            assert client.post(conversations, json={"knowledge_base_ids": invalid}).status_code == 422
        assert client.post(conversations, json={"knowledge_base_ids": [first, 0]}).status_code == 404
        assert client.post(conversations, json={"knowledge_base_ids": [first, 99999]}).status_code == 404
        payload = {"knowledge_base_ids": [second, first], "title": "双库历史"}
        assert client.post(f"{root}/knowledge-bases/{second}/conversations", json=payload).status_code == 422
        mixed = _data(client.post(conversations, json=payload), 201)
        item_id = mixed["id"]
        url = f"{conversations}/{item_id}"
        assert (mixed["scope"], mixed["knowledge_base_id"], mixed["knowledge_base_ids"]) == ("knowledge", second, [second, first])
        assert _data(client.get(url))["knowledge_base_ids"] == [second, first]
        for kb_id in (first, second):
            listed = _data(client.get(f"{root}/knowledge-bases/{kb_id}/conversations"))
            assert [item for item in listed if item["id"] == item_id][0]["knowledge_base_ids"] == [second, first]

        async def scope():
            async with get_session_factory()() as db:
                return (await service.get_ask_context(db, item_id)).knowledge_base_ids

        assert client.portal.call(scope) == (second, first)
        _data(client.patch(f"{root}/knowledge-bases/{second}", json={"archived": True}))
        assert client.post(conversations, json=payload).status_code == 409
        assert client.portal.call(scope) == (first,)
        changed = _data(client.patch(url, json={"compression_method": "mem0"}))
        assert changed["knowledge_base_ids"] == [second, first]
        _data(client.patch(f"{root}/knowledge-bases/{first}", json={"archived": True}))
        assert client.patch(url, json={"compression_method": "rolling"}).status_code == 409
        assert client.post(f"{url}/ask", json={"question": "请回答"}).status_code == 409
        assert _data(client.get(url))["title"] == "双库历史"

        _data(client.delete(f"{root}/knowledge-bases/{second}"))
        public = _data(client.get(conversations, params={"include_knowledge": "true"}))
        assert item_id in {item["id"] for item in public}
        _data(client.delete(f"{root}/knowledge-bases/{first}"))
        assert _data(client.get(f"{root}/knowledge-bases")) == []
        public = _data(client.get(conversations, params={"include_knowledge": "true"}))
        assert {item["id"] for item in public} == {ordinary["id"], legacy["id"], item_id}
        assert _data(client.get(url))["title"] == "双库历史"
        assert client.post(f"{url}/ask", json={"question": "继续提问"}).status_code == 404
        assert client.delete(f"{root}/knowledge-bases/0").status_code == 404


def test_method_switch_rebuilds_from_raw_history_and_preserves_old_runs(monkeypatch, tmp_path):
    database = _database(monkeypatch, tmp_path)
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")
    streams = []
    source_id = None
    records = set()

    async def stream(messages):
        streams.append(messages)
        yield model.ModelDelta("已确认。", input_tokens=30, output_tokens=4)

    async def complete(_messages, *, purpose):
        assert purpose == "summary"
        result = {"items": [{"text": "代号是蓝杉。", "source_message_ids": [source_id]}]}
        return model.ModelResult(json.dumps(result, ensure_ascii=False), 80, 10)

    async def put(scope, key, _text):
        new = (scope, key) not in records
        records.add((scope, key))
        return new

    async def recall(scope, keys, _question, *, limit=20):
        return [key for key in keys if (scope, key) in records][:limit]

    monkeypatch.setattr(model, "stream", stream)
    monkeypatch.setattr(model, "complete", complete)
    monkeypatch.setattr(mem0_store, "put", put)
    monkeypatch.setattr(mem0_store, "recall", recall)

    with _client(monkeypatch) as client:
        item = _data(client.post(conversations, json={"compression_method": "mem0"}), 201)
        conversation_id = item["id"]
        url = f"{conversations}/{conversation_id}"
        params = {"trigger_tokens": 200, "target_tokens": 100, "keep_turns": 1}
        assert "event: done" in client.post(f"{url}/ask", json={"question": "代号是蓝杉。" + "甲" * 210}).text
        source_id = _data(client.get(url))["messages"][0]["id"]
        result = client.post(f"{url}/ask", json={"question": "记住代号", "params": params})
        assert '"compression_status":"compressed"' in result.text and "event: done" in result.text
        before = _data(client.get(url))
        with closing(sqlite3.connect(database)) as connection:
            old_revision, = connection.execute("select revision from conversations where id=?", (conversation_id,)).fetchone()
            stored_mem0, = connection.execute("select mem0_records from conversation_memory").fetchone()
        assert json.loads(stored_mem0) and records

        async def old_context():
            async with get_session_factory()() as db:
                return await service.get_ask_context(db, conversation_id)

        stale = client.portal.call(old_context)
        with monkeypatch.context() as running:
            running.setattr(service, "active_asks", {conversation_id})
            assert client.patch(url, json={"compression_method": "rolling"}).status_code == 409
            same = _data(client.patch(url, json={"compression_method": "mem0"}))
            assert same["memory"] == before["memory"]
        assert client.patch(url, json={"compression_method": "unknown"}).status_code == 422
        changed = _data(client.patch(url, json={"compression_method": "rolling"}))
        assert changed["messages"] == before["messages"]
        assert changed["compression_method"] == "rolling"
        assert changed["memory"] == {
            "summary": "", "covered_message_id": None, "before_tokens": 0, "after_tokens": 0,
            "retained_turns": 0, "compressions": before["memory"]["compressions"],
            "history_tokens": sum(len(message["content"]) for message in before["messages"]), "summary_items": None,
        }
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("select revision from conversations where id=?", (conversation_id,)).fetchone() == (old_revision + 1,)
            assert connection.execute("select mem0_records from conversation_memory").fetchone() == (None,)
        assert records

        async def save_with_old_revision():
            async with get_session_factory()() as db:
                await service.save_answer(db, stale, question="旧请求", answer="旧回答", citations=[], params={},
                                          rewritten_question="旧请求", trace={}, tokens={}, memory=stale.memory)

        with pytest.raises(BusinessError) as conflict:
            client.portal.call(save_with_old_revision)
        assert conflict.value.status_code == 409
        assert "event: done" in client.post(f"{url}/ask", json={"question": "继续聊天"}).text
        assert streams[-1][1:-1] == [{"role": item["role"], "content": item["content"]} for item in before["messages"]]


def test_existing_database_adds_nullable_binding_column_idempotently(monkeypatch, tmp_path):
    database = _database(monkeypatch, tmp_path)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("create table conversations (id integer primary key)")
        connection.execute("insert into conversations values (27)")
        connection.commit()
    for _ in range(2):
        with _client(monkeypatch) as client:
            assert client.get(f"{root}/health").status_code == 200
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("select id, knowledge_base_ids from conversations").fetchall() == [(27, None)]
