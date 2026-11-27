"""数据库引擎与会话。默认 SQLite，换库只改 DATABASE_URL。"""

from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import config as settings
from app.core.config import root

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def database_url() -> str:
    """生命周期：调用。"""
    return settings.get("DATABASE_URL") or f"sqlite+aiosqlite:///{(settings.data_dir() / 'app.db').as_posix()}"


def clear_engine() -> None:
    """清理已缓存的引擎，供测试在改配置后重建。"""
    global _engine, _session_factory
    _engine = None
    _session_factory = None


def get_engine() -> AsyncEngine:
    """生命周期：实例。第一次调用时按当前配置创建。"""
    global _engine, _session_factory
    if _engine is None:
        url = database_url()
        if url.startswith("sqlite") and ":memory:" not in url:
            path = url.split("///", 1)[-1]
            file_path = Path(path)
            if not file_path.is_absolute():
                file_path = root / file_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            url = "sqlite+aiosqlite:///" + file_path.as_posix()
        kwargs: dict = {"hide_parameters": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in url:
                kwargs["poolclass"] = StaticPool
        _engine = create_async_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(_engine.sync_engine, "connect", _enable_foreign_keys)
        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _engine


def _enable_foreign_keys(connection, _record) -> None:
    """每个 SQLite 连接都校验外键。"""
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


async def close_db() -> None:
    """关闭应用自己的数据库连接池。"""
    engine = _engine
    clear_engine()
    if engine is not None:
        await engine.dispose()


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """返回当前引擎对应的会话工厂。"""
    get_engine()
    assert _session_factory is not None
    return _session_factory


async def init_db() -> None:
    """只创建缺失的表，不修改已有表。"""
    from app.core.database.base import BaseRecord

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(BaseRecord.metadata.create_all)


async def get_db():
    """每个请求一个会话。出错时回滚，结束时关闭。"""
    db = get_session_factory()()
    try:
        yield db
    except BaseException:
        if db.in_transaction():
            await db.rollback()
        raise
    finally:
        await db.close()
