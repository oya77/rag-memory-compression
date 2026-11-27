"""FastAPI 应用的启动与路由装配。"""

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.ai.memory.long_term import mem0_store
from app.core import config
from app.core.database.session import close_db, init_db
from app.core.exceptions.handlers import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.core.middleware.http import HttpAccessLogMiddleware
from app.core.responses.response import ok
from app.model_registry import register_models
from app.modules.knowledge.service import close_knowledge, init_knowledge
from app.router_registry import register_routers
from migrations.conversation_storage import upgrade_conversation_storage

logger = get_logger("common")


@asynccontextmanager
async def lifespan(app: FastAPI):
    register_models()
    try:
        await init_db()
        await upgrade_conversation_storage()
        await init_knowledge()
        logger.info("服务启动")
        yield
    finally:
        try:
            await close_knowledge()
        finally:
            try:
                await mem0_store.close()
            finally:
                await close_db()
        logger.info("服务关闭")


def create_app(*, eval_history_mode: Literal["full", "recent", "rolling"] | None = None) -> FastAPI:
    setup_logging()
    app = FastAPI(title="RAG 会话记忆压缩", version="0.1.0", lifespan=lifespan)
    app.state.eval_history_mode = eval_history_mode
    app.add_middleware(
        CORSMiddleware, allow_origins=config.allowed_origins(), allow_methods=["*"],
        allow_headers=["*"], expose_headers=["X-Request-ID"],
    )
    app.add_middleware(HttpAccessLogMiddleware)
    register_exception_handlers(app)
    register_routers(app)

    @app.get("/api/v1/health", tags=["系统"])
    async def health():
        return ok({"status": "ok", "version": app.version, "provider_configured": bool(config.provider_key())})

    return app


app = create_app()
