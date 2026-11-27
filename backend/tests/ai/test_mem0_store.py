"""用真实 Mem0 与本地 Qdrant 验证记忆索引的回放语义。"""

import asyncio
from types import SimpleNamespace

import pytest
from openai.resources.embeddings import Embeddings

from app.ai.memory.long_term import mem0_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-api-key")
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("RAG_EMBEDDING_MODEL", "test-embedding")
    monkeypatch.setenv("RAG_EMBEDDING_DIMENSIONS", "2")

    def embed(self, *, input, model, dimensions, **kwargs):
        assert model == "test-embedding"
        assert dimensions == 2
        assert str(self._client.base_url) == "http://127.0.0.1:1/v1/"
        vectors = [[0.0, 1.0] if "预算" in text else [1.0, 0.0] for text in input]
        return SimpleNamespace(data=[SimpleNamespace(embedding=vector) for vector in vectors])

    monkeypatch.setattr(Embeddings, "create", embed)
    yield tmp_path
    asyncio.run(mem0_store.close())


def test_mem0_store_reopens_and_scopes_recall_to_active_records(store):
    async def run():
        assert await mem0_store.put("库1:会话1", "old", "蓝杉原预算 300 元。")
        assert await mem0_store.put("库1:会话1", "new", "蓝杉当前预算 180 元。")
        assert await mem0_store.put("库1:会话1", "code", "代号是蓝杉。")
        assert await mem0_store.put("库1:会话2", "other", "另一个项目预算 800 元。")
        await mem0_store.close()

        assert not await mem0_store.put("库1:会话1", "new", "蓝杉当前预算 180 元。")
        assert await mem0_store.recall("库1:会话1", ["other", "code", "new"], "目前预算？", limit=1) == ["new"]
        assert await mem0_store.recall("库1:会话1", ["other"], "预算？") == []
        assert await mem0_store.recall("库1:会话2", ["other", "new"], "预算？") == ["other"]
        assert await mem0_store.recall("库1:会话1", [], "预算？") == []

    asyncio.run(run())
    assert (store / "mem0" / "qdrant").is_dir()
    assert (store / "mem0" / "history.db").is_file()


def test_concurrent_retries_write_one_record(store):
    async def run():
        attempts = await asyncio.gather(*(
            mem0_store.put("库2:会话1", "same-key", "代号是云帆。")
            for _ in range(3)
        ))
        assert attempts.count(True) == 1
        assert await mem0_store.recall("库2:会话1", ["same-key"], "代号？") == ["same-key"]

    asyncio.run(run())
