"""统一安装已经实现的业务路由。"""

from fastapi import FastAPI

from app.modules.conversation.router import router as conversation_router
from app.modules.knowledge.router import router as knowledge_router
from app.qa.router import router as qa_router


def register_routers(app: FastAPI) -> None:
    """统一安装首版业务路由。"""
    app.include_router(knowledge_router, prefix="/api/v1")
    app.include_router(conversation_router, prefix="/api/v1")
    app.include_router(qa_router, prefix="/api/v1")
