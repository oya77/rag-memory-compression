"""手动压缩与已保存报告的接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database.session import get_db
from app.core.responses.response import ok
from app.modules.conversation.compression_reports import compress_now, list_reports
from app.modules.conversation.schemas import AskParams, compression_type

router = APIRouter(tags=["压缩报告"])
db_session = Annotated[AsyncSession, Depends(get_db)]


class CompressionRequest(BaseModel):
    params: AskParams = Field(default_factory=AskParams)
    compression_method: compression_type | None = None


@router.get("/conversations/{conversation_id}/compression-reports")
async def reports(conversation_id: int, db: db_session):
    return ok(await list_reports(db, conversation_id))


@router.post("/conversations/{conversation_id}/compress")
async def compress(conversation_id: int, db: db_session, payload: CompressionRequest | None = None):
    payload = payload or CompressionRequest()
    return ok(await compress_now(db, conversation_id, payload.params, method=payload.compression_method))
