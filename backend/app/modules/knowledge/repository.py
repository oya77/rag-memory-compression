"""知识库的查询、写入与索引状态更新。"""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.database.repository import RecordRepository
from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase


@dataclass(frozen=True)
class IndexJob:
    kb_id: int
    document_id: int
    number: int
    filename: str
    content: bytes


class KnowledgeRepository:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.bases = RecordRepository(db, KnowledgeBase)
        self.documents = RecordRepository(db, Document)
        self.versions = RecordRepository(db, DocumentVersion)

    async def list_bases(self, archived: bool | None) -> list[KnowledgeBase]:
        query = self.bases.query()
        if archived is not None:
            query = query.where(KnowledgeBase.archived.is_(archived))
        return list(await self.db.scalars(query.order_by(KnowledgeBase.archived, KnowledgeBase.id)))

    async def lock_base(self, kb_id: int) -> KnowledgeBase | None:
        # SQLite 没有行级 FOR UPDATE。先做短写入，串行化同库的检查和变更。
        await self.db.execute(
            update(KnowledgeBase)
            .where(KnowledgeBase.id == kb_id, KnowledgeBase.is_deleted.is_(False))
            .values(updated_at=KnowledgeBase.updated_at)
            .execution_options(synchronize_session=False)
        )
        return await self.db.scalar(
            self.bases.query(KnowledgeBase.id == kb_id).execution_options(populate_existing=True)
        )

    async def document_kb_id(self, document_id: int) -> int | None:
        return await self.db.scalar(
            select(Document.kb_id).where(Document.id == document_id, Document.is_deleted.is_(False))
        )

    def _latest_id(self):
        return (
            select(func.max(DocumentVersion.id))
            .where(DocumentVersion.document_id == Document.id, DocumentVersion.is_deleted.is_(False))
            .correlate(Document)
            .scalar_subquery()
        )

    def _document_rows(self):
        latest = aliased(DocumentVersion)
        current = aliased(DocumentVersion)
        return (
            select(Document, current, latest)
            .join_from(Document, latest, latest.id == self._latest_id())
            .outerjoin_from(Document, current, current.id == Document.current_version_id)
            .where(Document.is_deleted.is_(False))
            .execution_options(populate_existing=True)
        )

    async def list_documents(self, kb_id: int):
        rows = await self.db.execute(
            self._document_rows()
            .where(Document.kb_id == kb_id)
            .order_by(Document.id.desc())
        )
        return rows.all()

    async def remove_base_documents(self, kb_id: int) -> None:
        active = (Document.kb_id == kb_id, Document.is_deleted.is_(False))
        await self.db.execute(
            update(DocumentVersion)
            .where(DocumentVersion.document_id.in_(select(Document.id).where(*active)),
                   DocumentVersion.status == "processing")
            .values(status="failed", error_message="知识库已删除")
        )
        await self.db.execute(update(Document).where(*active).values(is_deleted=True))

    async def document_row(self, document_id: int):
        result = await self.db.execute(self._document_rows().where(Document.id == document_id))
        return result.one_or_none()

    async def preview(self, version_id: int) -> tuple[str, list[dict]]:
        result = await self.db.execute(
            select(DocumentVersion.preview, DocumentVersion.chunks).where(DocumentVersion.id == version_id)
        )
        preview, chunks = result.one()
        return preview, chunks

    async def retrieval_chunks(self, version_ids: Sequence[int]) -> list[dict]:
        rows = await self.db.execute(
            select(DocumentVersion.id, DocumentVersion.filename, DocumentVersion.document_id,
                   DocumentVersion.number, Document.kb_id, DocumentVersion.chunks)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(DocumentVersion.id.in_(version_ids), DocumentVersion.is_deleted.is_(False),
                   DocumentVersion.status == "ready", Document.is_deleted.is_(False))
            .order_by(DocumentVersion.id)
        )
        return [
            {**chunk, "kb_id": kb_id, "version_id": version_id, "document_id": doc_id, "filename": filename,
             "version_number": number, "chunk_index": index, "chunk_id": f"{version_id}:{index}"}
            for version_id, filename, doc_id, number, kb_id, chunks in rows
            for index, chunk in enumerate(chunks or [])
        ]

    async def duplicate_filename(self, kb_id: int, file_hash: str) -> str | None:
        return await self.db.scalar(
            select(DocumentVersion.filename)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(
                Document.kb_id == kb_id,
                Document.is_deleted.is_(False),
                DocumentVersion.is_deleted.is_(False),
                DocumentVersion.file_hash == file_hash,
                or_(
                    DocumentVersion.id == Document.current_version_id,
                    DocumentVersion.id == self._latest_id(),
                ),
            )
            .order_by(DocumentVersion.id)
            .limit(1)
        )

    async def active_versions(self, kb_id: int) -> list[int]:
        return list(await self.db.scalars(
            select(DocumentVersion.id)
            .join(Document, Document.current_version_id == DocumentVersion.id)
            .join(KnowledgeBase, KnowledgeBase.id == Document.kb_id)
            .where(
                Document.kb_id == kb_id,
                KnowledgeBase.archived.is_(False),
                KnowledgeBase.is_deleted.is_(False),
                Document.is_deleted.is_(False),
                DocumentVersion.is_deleted.is_(False),
                DocumentVersion.status == "ready",
            )
            .order_by(Document.id)
        ))

    async def search_rows(self, kb_ids: tuple[int, ...]):
        result = await self.db.execute(
            select(KnowledgeBase, DocumentVersion.id)
            .outerjoin(Document, and_(Document.kb_id == KnowledgeBase.id, Document.is_deleted.is_(False)))
            .outerjoin(DocumentVersion, and_(
                DocumentVersion.id == Document.current_version_id,
                DocumentVersion.document_id == Document.id,
                DocumentVersion.is_deleted.is_(False),
                DocumentVersion.status == "ready",
            ))
            .where(
                KnowledgeBase.id.in_(kb_ids),
                KnowledgeBase.archived.is_(False),
                KnowledgeBase.is_deleted.is_(False),
            )
            .order_by(Document.id)
        )
        return result.all()

    async def citation_records(self, version_ids: set[int]) -> dict[int, tuple[bool, int | None]]:
        if not version_ids:
            return {}
        result = await self.db.execute(
            select(DocumentVersion.id, Document.is_deleted, Document.current_version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(DocumentVersion.id.in_(version_ids), DocumentVersion.is_deleted.is_(False))
        )
        return {version_id: (removed, current_id) for version_id, removed, current_id in result}

    async def claim_job(self, version_id: int) -> IndexJob | None:
        document_exists = (
            select(Document.id)
            .where(Document.id == DocumentVersion.document_id, Document.is_deleted.is_(False))
            .exists()
        )
        result = await self.db.execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.id == version_id,
                DocumentVersion.status == "processing",
                DocumentVersion.stage == "queued",
                document_exists,
            )
            .values(stage="parsing")
        )
        if not result.rowcount:
            return None
        result = await self.db.execute(
            select(Document.kb_id, Document.id, DocumentVersion.number, DocumentVersion.filename, DocumentVersion.source)
            .join(DocumentVersion, DocumentVersion.document_id == Document.id)
            .where(DocumentVersion.id == version_id)
        )
        return IndexJob(*result.one())

    async def advance_index(self, version_id: int, expected_stage: str, **values) -> bool:
        result = await self.db.execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.id == version_id,
                DocumentVersion.status == "processing",
                DocumentVersion.stage == expected_stage,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)

    async def finish_index(self, document_id: int, version_id: int, embedding_model: str) -> None:
        locked = await self.db.execute(
            update(Document)
            .where(Document.id == document_id, Document.is_deleted.is_(False))
            .values(updated_at=Document.updated_at)
        )
        if locked.rowcount and await self.advance_index(
            version_id, "indexing", status="ready", stage="complete", embedding_model=embedding_model
        ):
            await self.db.execute(
                update(Document).where(Document.id == document_id).values(current_version_id=version_id)
            )

    async def fail_index(self, message: str, *, version_id: int | None = None) -> None:
        statement = update(DocumentVersion).where(DocumentVersion.status == "processing")
        if version_id is not None:
            statement = statement.where(DocumentVersion.id == version_id)
        await self.db.execute(statement.values(status="failed", error_message=message))
