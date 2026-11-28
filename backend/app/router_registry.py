"""统一安装已经实现的业务路由。"""

from fastapi import FastAPI

from app.ai.agents.chat_agent.router import router as qa_router
from app.ai.memory.experiments.router import router as experiments_router
from app.modules.conversation.compression_router import router as compression_router
from app.modules.conversation.router import router as conversation_router
from app.modules.knowledge.router import router as knowledge_router


def register_routers(app: FastAPI) -> None:
    """统一安装首版业务路由。"""
    app.include_router(knowledge_router, prefix="/api/v1")
    app.include_router(conversation_router, prefix="/api/v1")
    app.include_router(compression_router, prefix="/api/v1")
    app.include_router(qa_router, prefix="/api/v1")
    app.include_router(experiments_router, prefix="/api/v1")
