"""流式问答入口。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database.session import get_db
from app.modules.conversation import service as conversation
from app.modules.conversation.schemas import AskRequest
from app.qa.service import ask_events

router = APIRouter(tags=["问答"])


async def _ask_guard(conversation_id: int):
    async with conversation.ask_guard(conversation_id):
        yield


@router.post(
    "/conversations/{conversation_id}/ask",
    dependencies=[Depends(_ask_guard)],
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def ask(
    conversation_id: int,
    payload: AskRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StreamingResponse:
    context = await conversation.get_ask_context(db, conversation_id)
    return StreamingResponse(
        ask_events(db, context, payload),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
