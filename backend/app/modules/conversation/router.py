"""会话列表、创建、详情、改名和归档入口。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database.session import get_db
from app.core.responses import response
from app.modules.conversation import service
from app.modules.conversation.schemas import ConversationCreate, ConversationUpdate

router = APIRouter(tags=["会话"])
db_session = Annotated[AsyncSession, Depends(get_db)]


@router.get("/knowledge-bases/{kb_id}/conversations")
async def list_conversations(kb_id: int, db: db_session, archived: bool | None = None):
    return response.ok(await service.list_conversations(db, kb_id, archived))


@router.post("/knowledge-bases/{kb_id}/conversations", status_code=201)
async def create_conversation(kb_id: int, db: db_session, payload: ConversationCreate | None = None):
    return response.ok(await service.create_conversation(db, kb_id, payload or ConversationCreate()), code=201)


@router.get("/conversations")
async def list_ordinary_conversations(db: db_session, archived: bool | None = None, include_knowledge: bool = False):
    if include_knowledge:
        return response.ok(await service.list_visible_conversations(db, archived))
    return response.ok(await service.list_ordinary_conversations(db, archived))


@router.post("/conversations", status_code=201)
async def create_ordinary_conversation(db: db_session, payload: ConversationCreate | None = None):
    return response.ok(await service.create_ordinary_conversation(db, payload or ConversationCreate()), code=201)


@router.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: int, db: db_session):
    return response.ok(await service.get_conversation(db, conversation_id))


@router.patch("/conversations/{conversation_id}")
async def update_conversation(conversation_id: int, payload: ConversationUpdate, db: db_session):
    return response.ok(await service.update_conversation(db, conversation_id, payload))
