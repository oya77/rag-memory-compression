"""知识库规则、索引任务和问答可用的检索范围。"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import PureWindowsPath

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.ai.llm.providers import dashscope as model
from app.ai.rag.ingestion.parsing import (
    CHUNK_OVERLAP_TOKENS,
    MAX_CHUNK_TOKENS,
    detect_file_type,
    parse_document,
)
from app.ai.rag.retrieval import hybrid, qdrant
from app.core.database.session import get_session_factory
from app.core.database.transaction import UnitOfWork
from app.core.exceptions.errors import BusinessError
from app.core.logging import get_logger
from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.schemas import (
    DocumentDetail,
    DocumentView,
    FileInput,
    KnowledgeBaseCreate,
    KnowledgeBasePatch,
    KnowledgeBaseView,
    UploadRejection,
    UploadResult,
    VersionView,
)

MAX_FILE_BYTES = 20 * 1024 * 1024
ordinary_base_id = 0
_ordinary_marker = "githubpro:internal:ordinary-conversations:v1"
logger = get_logger("knowledge")


@dataclass(frozen=True)
class SearchSource:
    id: int
    name: str
    version_ids: tuple[int, ...]


def is_ordinary_base(row: KnowledgeBase) -> bool:
    return row.id == ordinary_base_id and row.description == _ordinary_marker


def _require_base(row: KnowledgeBase | None, *, writable: bool = False) -> KnowledgeBase:
    if row is None or is_ordinary_base(row):
        raise BusinessError(404, "知识库不存在")
    if writable and row.archived:
        raise BusinessError(409, "请恢复知识库后继续操作")
    return row


async def list_knowledge_bases(db: AsyncSession, archived: bool | None = None) -> list[KnowledgeBaseView]:
    rows = await KnowledgeRepository(db).list_bases(archived)
    return [KnowledgeBaseView.model_validate(row) for row in rows if not is_ordinary_base(row)]


async def get_knowledge_base(db: AsyncSession, kb_id: int) -> KnowledgeBaseView:
    row = _require_base(await KnowledgeRepository(db).bases.get(kb_id))
    return KnowledgeBaseView.model_validate(row)


async def create_knowledge_base(db: AsyncSession, payload: KnowledgeBaseCreate) -> KnowledgeBaseView:
    if payload.description == _ordinary_marker:
        raise BusinessError(422, "描述使用了系统保留值")
    async with UnitOfWork(db).transaction():
        row = await KnowledgeRepository(db).bases.add(KnowledgeBase(**payload.model_dump()))
    return KnowledgeBaseView.model_validate(row)


async def update_knowledge_base(
    db: AsyncSession, kb_id: int, payload: KnowledgeBasePatch
) -> KnowledgeBaseView:
    async with UnitOfWork(db).transaction():
        row = _require_base(await KnowledgeRepository(db).lock_base(kb_id))
        changes = payload.model_dump(exclude_unset=True)
        if "description" in changes:
            changes["description"] = changes["description"] or ""
            if changes["description"] == _ordinary_marker:
                raise BusinessError(422, "描述使用了系统保留值")
        for field, value in changes.items():
            setattr(row, field, value)
        await db.flush()
    return KnowledgeBaseView.model_validate(row)


async def remove_knowledge_base(db: AsyncSession, kb_id: int) -> None:
    repo = KnowledgeRepository(db)
    async with UnitOfWork(db).transaction():
        row = _require_base(await repo.lock_base(kb_id))
        await repo.remove_base_documents(kb_id)
        await repo.bases.mark_deleted(row)


async def has_ordinary_base(db: AsyncSession) -> bool:
    row = await KnowledgeRepository(db).bases.get(ordinary_base_id, include_deleted=True)
    return row is not None and is_ordinary_base(row)


async def ensure_ordinary_base(db: AsyncSession) -> int:
    """在调用方的会话写事务中惰性获得身份固定的普通会话空间。"""
    await db.execute(insert(KnowledgeBase).values(
        id=ordinary_base_id, name="普通会话", description=_ordinary_marker,
    ).on_conflict_do_nothing(index_elements=[KnowledgeBase.id]))
    row = await KnowledgeRepository(db).bases.get(ordinary_base_id)
    if row is None or not is_ordinary_base(row):
        raise BusinessError(409, "普通会话保留空间不可用，已有知识库保持原样")
    if row.archived:
        raise BusinessError(409, "普通会话空间不可用")
    return row.id


async def open_conversation_base(db: AsyncSession, kb_id: int) -> bool:
    """检查会话归属状态，并返回该会话是否使用内部普通空间。"""
    row = await KnowledgeRepository(db).bases.get(kb_id)
    if row is None:
        raise BusinessError(404, "知识库不存在")
    ordinary = is_ordinary_base(row)
    if row.archived:
        message = "普通会话空间不可用" if ordinary else "知识库已归档，请恢复后继续操作"
        raise BusinessError(409, message)
    return ordinary


def _document_view(doc: Document, current: DocumentVersion | None, latest: DocumentVersion) -> DocumentView:
    shown = current or latest
    return DocumentView(
        id=doc.id,
        kb_id=doc.kb_id,
        filename=shown.filename,
        file_type=shown.file_type,
        created_at=doc.created_at,
        updated_at=latest.updated_at,
        status=latest.status,
        current_version=VersionView.model_validate(current) if current else None,
        latest_version=VersionView.model_validate(latest),
    )


async def _document_row(repo: KnowledgeRepository, document_id: int):
    row = await repo.document_row(document_id)
    if row is None:
        raise BusinessError(404, "文档不存在")
    return row


async def _lock_document(repo: KnowledgeRepository, document_id: int):
    kb_id = await repo.document_kb_id(document_id)
    if kb_id is None:
        raise BusinessError(404, "文档不存在")
    base = await repo.lock_base(kb_id)
    if base is not None and is_ordinary_base(base):
        raise BusinessError(404, "文档不存在")
    _require_base(base, writable=True)
    return await _document_row(repo, document_id)


async def list_documents(db: AsyncSession, kb_id: int) -> list[DocumentView]:
    repo = KnowledgeRepository(db)
    _require_base(await repo.bases.get(kb_id))
    return [_document_view(*row) for row in await repo.list_documents(kb_id)]


async def get_document(db: AsyncSession, document_id: int) -> DocumentDetail:
    repo = KnowledgeRepository(db)
    doc, current, latest = await _document_row(repo, document_id)
    if doc.kb_id == ordinary_base_id and await has_ordinary_base(db):
        raise BusinessError(404, "文档不存在")
    preview, chunks = await repo.preview((current or latest).id)
    return DocumentDetail(
        **_document_view(doc, current, latest).model_dump(),
        preview=preview,
        chunks=chunks,
        max_chunk_tokens=MAX_CHUNK_TOKENS,
        chunk_overlap_tokens=CHUNK_OVERLAP_TOKENS,
    )


async def _prepare_version(repo: KnowledgeRepository, kb_id: int, file: FileInput) -> DocumentVersion:
    filename = PureWindowsPath(file.filename).name.strip()
    if len(filename) > 255:
        raise BusinessError(422, "文件名不能超过 255 个字符")
    if not file.content:
        raise BusinessError(422, "文件内容为空")
    if len(file.content) > MAX_FILE_BYTES:
        raise BusinessError(413, "单个文件不能超过 20 MiB")
    file_type = detect_file_type(filename)
    file_hash = sha256(file.content).hexdigest()
    duplicate = await repo.duplicate_filename(kb_id, file_hash)
    if duplicate is not None:
        raise BusinessError(409, f"知识库中已存在相同内容的文档「{duplicate}」")
    return DocumentVersion(
        filename=filename, file_type=file_type, file_hash=file_hash,
        byte_size=len(file.content), source=file.content,
    )


async def upload_documents(db: AsyncSession, kb_id: int, files: Sequence[FileInput]) -> UploadResult:
    if not files:
        raise BusinessError(422, "请选择要上传的文件")
    repo = KnowledgeRepository(db)
    items = []
    rejected = []
    async with UnitOfWork(db).transaction():
        _require_base(await repo.lock_base(kb_id), writable=True)
        for file in files:
            try:
                version = await _prepare_version(repo, kb_id, file)
            except BusinessError as exc:
                rejected.append(UploadRejection(
                    filename=PureWindowsPath(file.filename).name,
                    status_code=exc.status_code,
                    message=exc.detail,
                ))
                continue
            document = await repo.documents.add(Document(kb_id=kb_id))
            version.document_id = document.id
            version.number = 1
            await repo.versions.add(version)
            items.append(_document_view(document, None, version))
        if not items:
            first = rejected[0]
            raise BusinessError(first.status_code, first.message)
    return UploadResult(items=items, rejected=rejected)


async def replace_document(db: AsyncSession, document_id: int, file: FileInput) -> DocumentView:
    repo = KnowledgeRepository(db)
    async with UnitOfWork(db).transaction():
        doc, current, latest = await _lock_document(repo, document_id)
        if latest.status == "processing":
            raise BusinessError(409, "该文档正在建立索引")
        version = await _prepare_version(repo, doc.kb_id, file)
        version.document_id = doc.id
        version.number = latest.number + 1
        await repo.versions.add(version)
        view = _document_view(doc, current, version)
    return view


async def retry_document(db: AsyncSession, document_id: int) -> DocumentView:
    repo = KnowledgeRepository(db)
    async with UnitOfWork(db).transaction():
        doc, current, latest = await _lock_document(repo, document_id)
        if latest.status != "failed":
            raise BusinessError(409, "只有索引失败的文档可以重试")
        latest.status = "processing"
        latest.stage = "queued"
        latest.error_message = None
        await db.flush()
        view = _document_view(doc, current, latest)
    return view


async def remove_document(db: AsyncSession, document_id: int) -> None:
    repo = KnowledgeRepository(db)
    async with UnitOfWork(db).transaction():
        doc, _, latest = await _lock_document(repo, document_id)
        await repo.documents.mark_deleted(doc)
        if latest.status == "processing":
            await repo.fail_index("文档已移出", version_id=latest.id)


async def get_search_scope(db: AsyncSession, kb_id: int) -> list[int]:
    """归档库拒绝新问答，空知识库返回空的版本范围。"""
    repo = KnowledgeRepository(db)
    _require_base(await repo.bases.get(kb_id), writable=True)
    return await repo.active_versions(kb_id)


async def retrieve_chunks(kb_id: int, version_ids: Sequence[int], query: str, top_k: int) -> list[dict]:
    """在调用方指定的知识库和版本集合中检索。"""
    if not version_ids or top_k <= 0:
        return []
    vector, = await model.embed([query])
    return await qdrant.search_chunks(kb_id, list(version_ids), vector, top_k)


async def get_search_sources(db: AsyncSession, kb_ids: tuple[int, ...]) -> list[SearchSource]:
    """读取选中且可见的知识库，以及各库当前有效的文档版本。"""
    if not kb_ids:
        return []
    selected: dict[int, tuple[str, list[int]]] = {}
    for base, version_id in await KnowledgeRepository(db).search_rows(kb_ids):
        if is_ordinary_base(base):
            continue
        _, versions = selected.setdefault(base.id, (base.name, []))
        if version_id is not None:
            versions.append(version_id)
    sources = []
    for kb_id in dict.fromkeys(kb_ids):
        if kb_id in selected:
            name, versions = selected[kb_id]
            sources.append(SearchSource(kb_id, name, tuple(versions)))
    return sources


async def followup_topics(db: AsyncSession, kb_ids: tuple[int, ...]) -> list[dict]:
    topics = []
    for source in await get_search_sources(db, kb_ids):
        if not source.version_ids:
            continue
        names = await db.scalars(
            select(DocumentVersion.filename)
            .where(DocumentVersion.id.in_(source.version_ids[:16]))
            .order_by(DocumentVersion.id)
        )
        topics.append({"name": source.name, "documents": list(names)})
    return topics


async def retrieve_scoped_chunks(
    db: AsyncSession, kb_ids: tuple[int, ...], query: str, top_k: int,
    *, question: str, recent_questions: Sequence[str],
) -> tuple[list[SearchSource], list[dict], bool, dict]:
    """从有效版本做两路召回，再精排到回答所需片段数。"""
    async with db.begin():
        sources = await get_search_sources(db, kb_ids)
    if not any(source.version_ids for source in sources) or top_k <= 0:
        return sources, [], False, {}
    vector, = await model.embed([query])
    # 嵌入模型响应前，资料可能已经归档、被移出或切换了版本。
    async with db.begin():
        sources = await get_search_sources(db, kb_ids)
        scope = {source.id: source.version_ids for source in sources if source.version_ids}
        version_ids = [version for versions in scope.values() for version in versions]
        corpus = await KnowledgeRepository(db).retrieval_chunks(version_ids) if version_ids else []
    if not scope:
        return sources, [], True, {}
    names = {source.id: source.name for source in sources}
    limit = max(24, top_k * 2)
    vectors, lexical = await asyncio.gather(
        qdrant.search_scoped_chunks(scope, vector, limit),
        run_in_threadpool(hybrid.bm25, corpus, query, limit),
    )
    candidates = hybrid.fuse(vectors, lexical)
    chunks, ranking = await hybrid.rerank(candidates, question, query, recent_questions, top_k)
    return sources, [
        {**chunk, "knowledge_base_id": chunk["kb_id"], "knowledge_base_name": names[chunk["kb_id"]]}
        for chunk in chunks
    ], True, {
        "candidate_counts": {"vector": len(vectors), "bm25": len(lexical), "merged": len(candidates)},
        "rerank": ranking,
    }


async def citation_statuses(db: AsyncSession, citations: Sequence[Mapping[str, object]]) -> list[dict]:
    """用版本号查询当前状态，原样保留历史引用携带的片段和出处。"""
    records = await KnowledgeRepository(db).citation_records({
        value for citation in citations if type(value := citation.get("version_id")) is int
    })
    result = []
    for citation in citations:
        version_id = citation.get("version_id")
        removed, current_id = records.get(version_id, (True, None)) if type(version_id) is int else (True, None)
        status = "removed" if removed else "current" if current_id == version_id else "old"
        result.append({**citation, "status": status})
    return result


async def index_version(version_id: int) -> None:
    """独立任务从数据库读取原件，索引成功后再切换检索所用版本。"""
    async with get_session_factory()() as db:
        repo = KnowledgeRepository(db)
        uow = UnitOfWork(db)
        async with uow.transaction():
            job = await repo.claim_job(version_id)
        if job is None:
            return
        try:
            parsed = await run_in_threadpool(parse_document, job.filename, job.content)
            chunks = [
                {
                    **asdict(chunk),
                    "kb_id": job.kb_id,
                    "document_id": job.document_id,
                    "version_id": version_id,
                    "version_number": job.number,
                    "filename": job.filename,
                    "file_type": parsed.file_type,
                    "chunk_index": index,
                    "chunk_id": f"{version_id}:{index}",
                }
                for index, chunk in enumerate(parsed.chunks)
            ]
            async with uow.transaction():
                if not await repo.advance_index(
                    version_id, "parsing", stage="embedding",
                    preview=parsed.preview, chunks=chunks, chunk_count=len(chunks),
                ):
                    return
            embedding_model = model.embedding_model()
            vectors = await model.embed([chunk["text"] for chunk in chunks])
            async with uow.transaction():
                if not await repo.advance_index(version_id, "embedding", stage="indexing"):
                    return
            # 重试可能遇到前一次只写入了一部分点的情况。
            await qdrant.remove_version(job.kb_id, version_id)
            await qdrant.upsert_chunks(job.kb_id, version_id, chunks, vectors)
            async with uow.transaction():
                await repo.finish_index(job.document_id, version_id, embedding_model)
        except Exception as exc:
            message = exc.detail if isinstance(exc, BusinessError) else "建立文档索引失败，请重试"
            logger.warning("文档索引失败 version_id={} error_type={}", version_id, type(exc).__name__)
            async with uow.transaction():
                await repo.fail_index(message[:255], version_id=version_id)


async def init_knowledge() -> None:
    """数据库建表后启动向量存储，并恢复上次进程退出时中断的状态。"""
    await qdrant.init_qdrant()
    async with get_session_factory()() as db:
        async with UnitOfWork(db).transaction():
            await KnowledgeRepository(db).fail_index("上次索引中断，请重试")


async def close_knowledge() -> None:
    """关闭此进程持有的向量存储客户端。"""
    await qdrant.close_qdrant()
