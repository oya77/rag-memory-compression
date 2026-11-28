"""知识库和文档的 HTTP 入口。"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database.session import get_db
from app.core.exceptions.errors import BusinessError
from app.core.responses.response import ok
from app.modules.knowledge import service
from app.modules.knowledge.schemas import FileInput, KnowledgeBaseCreate, KnowledgeBasePatch

router = APIRouter(tags=["知识库与文档"])
db_dep = Annotated[AsyncSession, Depends(get_db)]
MAX_BATCH_BYTES = 100 * 1024 * 1024


async def _read_file(file: UploadFile) -> FileInput:
    return FileInput(file.filename or "", await file.read(service.MAX_FILE_BYTES + 1))


@router.get("/knowledge-bases")
async def list_knowledge_bases(db: db_dep, archived: bool | None = None):
    return ok(await service.list_knowledge_bases(db, archived))


@router.post("/knowledge-bases", status_code=201)
async def create_knowledge_base(payload: KnowledgeBaseCreate, db: db_dep):
    return ok(await service.create_knowledge_base(db, payload), code=201)


@router.patch("/knowledge-bases/{kb_id}")
async def update_knowledge_base(kb_id: int, payload: KnowledgeBasePatch, db: db_dep):
    return ok(await service.update_knowledge_base(db, kb_id, payload))


@router.delete("/knowledge-bases/{kb_id}")
async def remove_knowledge_base(kb_id: int, db: db_dep):
    await service.remove_knowledge_base(db, kb_id)
    return ok()


@router.get("/knowledge-bases/{kb_id}/documents")
async def list_documents(kb_id: int, db: db_dep):
    return ok(await service.list_documents(db, kb_id))


@router.post("/knowledge-bases/{kb_id}/documents", status_code=201)
async def upload_documents(
    kb_id: int, files: Annotated[list[UploadFile], File()], db: db_dep, tasks: BackgroundTasks,
):
    batch = []
    size = 0
    for file in files:
        entry = await _read_file(file)
        size += len(entry.content)
        if size > MAX_BATCH_BYTES:
            raise BusinessError(413, "单批文件不能超过 100 MiB")
        batch.append(entry)
    result = await service.upload_documents(db, kb_id, batch)
    for document in result.items:
        tasks.add_task(service.index_version, document.latest_version.id)
    return ok(result, code=201)


@router.get("/documents/{document_id}")
async def get_document(document_id: int, db: db_dep):
    return ok(await service.get_document(db, document_id))


@router.post("/documents/{document_id}/replace", status_code=202)
async def replace_document(
    document_id: int, file: Annotated[UploadFile, File()], db: db_dep, tasks: BackgroundTasks,
):
    document = await service.replace_document(db, document_id, await _read_file(file))
    tasks.add_task(service.index_version, document.latest_version.id)
    return ok(document, code=202)


@router.post("/documents/{document_id}/retry", status_code=202)
async def retry_document(document_id: int, db: db_dep, tasks: BackgroundTasks):
    document = await service.retry_document(db, document_id)
    tasks.add_task(service.index_version, document.latest_version.id)
    return ok(document, code=202)


@router.delete("/documents/{document_id}")
async def remove_document(document_id: int, db: db_dep):
    await service.remove_document(db, document_id)
    return ok()
