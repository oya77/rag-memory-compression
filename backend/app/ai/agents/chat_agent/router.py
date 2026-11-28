"""流式问答入口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.agents.chat_agent.followups import suggest_followups
from app.ai.agents.chat_agent.service import ask_events
from app.core.database.session import get_db
from app.core.responses.response import ok
from app.modules.conversation import service as conversation
from app.modules.conversation.schemas import AskRequest

router = APIRouter(tags=["问答"])


@router.get("/conversations/{conversation_id}/followups/{answer_id}")
async def followups(conversation_id: int, answer_id: int, db: Annotated[AsyncSession, Depends(get_db)]):
    return ok(await suggest_followups(db, conversation_id, answer_id))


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
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StreamingResponse:
    context = await conversation.get_ask_context(db, conversation_id, history_mode=request.app.state.eval_history_mode)
    return StreamingResponse(
        ask_events(db, context, payload),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
