"""验证历史压缩的 API 合约、旧库升级和保存边界。"""

import sqlite3

from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.rag.retrieval import qdrant
from app.main import create_app


root = "/api/v1"


def test_create_persists_compression_method_and_additive_memory_contract(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    with TestClient(create_app()) as client:
        kb_id = client.post(f"{root}/knowledge-bases", json={"name": "压缩对照"}).json()["data"]["id"]
        url = f"{root}/knowledge-bases/{kb_id}/conversations"
        rolling = client.post(url, json={}).json()["data"]
        assert rolling["compression_method"] == "rolling"
        assert rolling["memory"]["summary_items"] is None
        assert client.post(url, json={"compression_method": "full"}).status_code == 422
        response = client.post(url, json={"compression_method": "mem0"})
        assert response.status_code == 201
        session_id = response.json()["data"]["id"]
        assert client.get(f"{root}/conversations/{session_id}").json()["data"]["compression_method"] == "mem0"


def test_ask_reports_unknown_provider_usage_instead_of_zero(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)

    async def stream(_messages):
        yield model.ModelDelta("收到")

    monkeypatch.setattr(model, "stream", stream)
    with TestClient(create_app()) as client:
        kb_id = client.post(f"{root}/knowledge-bases", json={"name": "用量检查"}).json()["data"]["id"]
        session_id = client.post(f"{root}/knowledge-bases/{kb_id}/conversations").json()["data"]["id"]
        url = f"{root}/conversations/{session_id}"
        response = client.post(f"{url}/ask", json={"question": "你好"})
        assert "event: done" in response.text
        run = client.get(url).json()["data"]["messages"][-1]["run"]
        assert run["tokens"]["answer"]["input_tokens"] is None
        assert run["tokens"]["answer"]["output_tokens"] is None
        assert run["tokens"]["total_tokens"] is None
        assert run["tokens"]["summary"]["input_tokens"] == 0
        assert run["trace"]["context"]["compression_method"] == "rolling"


def test_legacy_database_receives_columns_on_repeated_startup(monkeypatch, tmp_path):
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as connection:
        connection.execute("create table conversations (id integer primary key)")
        connection.execute("create table conversation_memory (id integer primary key, summary text)")
        connection.execute("insert into conversations values (1)")
        connection.execute("insert into conversation_memory values (1, '旧摘要')")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{database.as_posix()}")
    for _ in range(2):
        monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
        with TestClient(create_app()) as client:
            assert client.get(f"{root}/health").status_code == 200
    with sqlite3.connect(database) as connection:
        assert connection.execute("select compression_method from conversations").fetchone() == ("rolling",)
        assert connection.execute("select summary, summary_items from conversation_memory").fetchone() == ("旧摘要", None)
