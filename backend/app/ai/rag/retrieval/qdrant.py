"""管理文档切片向量，按知识库和有效版本检索。"""

from collections.abc import Mapping, Sequence
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ApiException, UnexpectedResponse

from app.core import config
from app.core.exceptions.errors import BusinessError

_collection = "rag_document_chunks"
_batch_size = 64
_client: AsyncQdrantClient | None = None


def _get_client() -> AsyncQdrantClient:
    global _client
    if _client is None:
        url = (config.get("QDRANT_URL") or "").strip()
        if url:
            _client = AsyncQdrantClient(url=url, api_key=config.get("QDRANT_API_KEY"))
        else:
            _client = AsyncQdrantClient(path=str(config.data_dir() / "qdrant"))
    return _client


async def init_qdrant() -> None:
    """打开本地落盘目录或创建远程客户端。"""
    _get_client()


async def close_qdrant() -> None:
    """释放客户端和本地存储锁。"""
    global _client
    client, _client = _client, None
    if client is not None:
        await client.close()


def _version_filter(kb_id: int, version_ids: list[int]) -> models.Filter:
    return models.Filter(must=[
        models.FieldCondition(key="kb_id", match=models.MatchValue(value=kb_id)),
        models.FieldCondition(key="version_id", match=models.MatchAny(any=version_ids)),
    ])


async def _ensure_collection(client: AsyncQdrantClient, size: int) -> None:
    if await client.collection_exists(_collection):
        return
    try:
        await client.create_collection(
            _collection, vectors_config=models.VectorParams(size=size, distance=models.Distance.COSINE),
        )
    except UnexpectedResponse:
        # 并行的远程请求可能已经创建了集合。
        if not await client.collection_exists(_collection):
            raise


async def upsert_chunks(
    kb_id: int, version_id: int, chunks: list[dict], vectors: list[list[float]],
) -> None:
    """写入完整版本的切片，重复提交相同切片时覆盖已有向量。"""
    if len(chunks) != len(vectors):
        raise ValueError("切片数量和向量数量必须一致")
    if not chunks:
        return
    client = _get_client()
    try:
        await _ensure_collection(client, len(vectors[0]))
        for start in range(0, len(chunks), _batch_size):
            stop = min(start + _batch_size, len(chunks))
            points = [
                models.PointStruct(
                    id=str(uuid5(NAMESPACE_URL, f"{_collection}:{kb_id}:{version_id}:{index}")),
                    vector=vectors[index],
                    payload={**chunks[index], "kb_id": kb_id, "version_id": version_id},
                )
                for index in range(start, stop)
            ]
            result = await client.upsert(_collection, points=points, wait=True)
            if result.status != models.UpdateStatus.COMPLETED:
                raise BusinessError(502, "Qdrant 未完成向量写入")
    except ApiException as exc:
        raise BusinessError(502, "Qdrant 向量写入失败") from exc


async def search_chunks(
    kb_id: int, version_ids: list[int], vector: list[float], top_k: int,
) -> list[dict]:
    """只召回指定知识库的有效版本，返回切片元数据和相似度。"""
    return await search_scoped_chunks({kb_id: version_ids}, vector, top_k)


async def search_scoped_chunks(
    scope: Mapping[int, Sequence[int]], vector: list[float], top_k: int,
) -> list[dict]:
    """对同一查询向量全局排序，相同原文只保留排名最高的出处。"""
    allowed = {kb_id: set(versions) for kb_id, versions in scope.items() if versions}
    if not allowed or top_k <= 0:
        return []
    filters = [_version_filter(kb_id, sorted(versions)) for kb_id, versions in allowed.items()]
    query_filter = filters[0] if len(filters) == 1 else models.Filter(should=filters)
    client = _get_client()
    chunks = []
    seen = set()
    offset = 0
    try:
        if not await client.collection_exists(_collection):
            return []
        while len(chunks) < top_k:
            result = await client.query_points(
                _collection, query=vector, query_filter=query_filter, limit=top_k, offset=offset,
                with_payload=True, with_vectors=False,
            )
            for point in result.points:
                payload = point.payload or {}
                kb_id, version_id = payload.get("kb_id"), payload.get("version_id")
                if type(kb_id) is not int or type(version_id) is not int or version_id not in allowed.get(kb_id, ()):
                    continue
                text = payload.get("text")
                if not isinstance(text, str) or not (key := text.strip()) or key in seen:
                    continue
                seen.add(key)
                chunks.append({**payload, "score": point.score})
                if len(chunks) == top_k:
                    break
            if len(result.points) < top_k:
                break
            offset += len(result.points)
    except ApiException as exc:
        raise BusinessError(502, "Qdrant 向量检索失败") from exc
    return chunks


async def remove_version(kb_id: int, version_id: int) -> None:
    """清理指定版本的向量，保留数据库中的文档和历史引用。"""
    client = _get_client()
    try:
        if not await client.collection_exists(_collection):
            return
        result = await client.delete(
            _collection, points_selector=models.FilterSelector(filter=_version_filter(kb_id, [version_id])),
            wait=True,
        )
        if result.status != models.UpdateStatus.COMPLETED:
            raise BusinessError(502, "Qdrant 未完成向量清理")
    except ApiException as exc:
        raise BusinessError(502, "Qdrant 向量清理失败") from exc
