"""用 Mem0 管理单会话的压缩要点向量。"""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from typing import TYPE_CHECKING

from app.core import config
from app.core.exceptions.errors import BusinessError

if TYPE_CHECKING:
    from mem0 import Memory

# 本地 Qdrant 的连接固定在同一线程，查询与去重写入串行执行。
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mem0")
_memory: Memory | None = None
_key_field = "compression_key"


def _get_memory() -> Memory:
    global _memory
    if _memory is not None:
        return _memory

    key = config.provider_key()
    if not key:
        raise BusinessError(503, "缺少百炼 API Key，无法使用 Mem0")
    path = config.data_dir() / "mem0"
    path.mkdir(parents=True, exist_ok=True)
    os.environ["MEM0_DIR"] = str(path)
    os.environ["MEM0_TELEMETRY"] = "false"
    from mem0 import Memory

    dims = config.embedding_dimensions()
    endpoint = {"api_key": key, "openai_base_url": config.provider_base_url()}
    _memory = Memory.from_config({
        "history_db_path": str(path / "history.db"),
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "path": str(path / "qdrant"),
                "collection_name": "rag_conversation_memories",
                "embedding_model_dims": dims,
                "on_disk": True,
            },
        },
        "llm": {
            "provider": "openai",
            "config": {**endpoint, "model": config.auxiliary_model()},
        },
        "embedder": {
            "provider": "openai",
            "config": {**endpoint, "model": config.embedding_model(), "embedding_dims": dims},
        },
    })
    return _memory


def _put(scope: str, key: str, text: str) -> bool:
    client = _get_memory()
    existing = client.get_all(filters={"run_id": scope, _key_field: key}, top_k=1)["results"]
    if existing:
        if existing[0]["memory"] != text:
            raise ValueError("Mem0 记忆键与已保存正文不一致")
        return False
    result = client.add(text, run_id=scope, infer=False, metadata={_key_field: key})
    if not result["results"]:
        raise RuntimeError("Mem0 没有保存压缩要点")
    return True


async def put(scope: str, key: str, text: str) -> bool:
    """首次写入返回 True。重试使用稳定键检查持久化记录。"""
    return await asyncio.get_running_loop().run_in_executor(_worker, _put, scope, key, text)


def _recall(scope: str, keys: list[str], question: str, limit: int) -> list[str]:
    records = _get_memory().search(
        question,
        top_k=min(limit, len(keys)),
        filters={"run_id": scope, _key_field: {"in": keys}},
    )["results"]
    allowed = set(keys)
    found = {}
    for record in records:
        key = (record.get("metadata") or {}).get(_key_field)
        if key in allowed and record.get("run_id") == scope:
            found[key] = None
    return list(found)


async def recall(scope: str, keys: list[str], question: str, *, limit: int = 20) -> list[str]:
    """返回当前会话内候选要点的稳定键，顺序沿用 Mem0 排名。"""
    if not keys or limit <= 0:
        return []
    candidates = list(dict.fromkeys(keys))
    return await asyncio.get_running_loop().run_in_executor(_worker, _recall, scope, candidates, question, limit)


def _close() -> None:
    global _memory
    client, _memory = _memory, None
    if client is None:
        return
    # Mem0 2.2.1 只关闭其历史数据库，向量索引和 HTTP 客户端一并释放。
    with ExitStack() as stack:
        stack.callback(client.vector_store.client.close)
        stack.callback(client.llm.client.close)
        stack.callback(client.embedding_model.client.close)
        stack.callback(client.close)


async def close() -> None:
    """释放本地索引锁和 SDK 连接。"""
    if _memory is not None:
        await asyncio.get_running_loop().run_in_executor(_worker, _close)
