"""写事务：嵌套调用只由最外层提交或回滚。"""

from contextlib import asynccontextmanager
from functools import partial, wraps
from inspect import signature

from app.core.logging import get_logger


class UnitOfWork:
    """挂在调用方传入的会话上，记录嵌套深度。"""

    def __init__(self, db):
        self.db = db

    @asynccontextmanager
    async def transaction(self):
        """最外层成功才提交，任一异常只由最外层回滚。"""
        key = "service_transaction_depth"
        failed = "service_transaction_failed"
        depth = self.db.info.get(key, 0)
        self.db.info[key] = depth + 1
        try:
            yield
            if depth == 0:
                if self.db.info.get(failed):
                    raise RuntimeError("嵌套业务操作失败，不能提交事务")
                await self.db.commit()
        except BaseException:
            self.db.info[failed] = True
            if depth == 0:
                await self.db.rollback()
            raise
        finally:
            if depth == 0:
                self.db.info.pop(key, None)
                self.db.info.pop(failed, None)
            else:
                self.db.info[key] = depth


def transactional(function=None, *, channel: str | None = None):
    """包住一次写入。成功日志只在最外层提交之后写。"""
    if function is None:
        return partial(transactional, channel=channel)
    call = signature(function)

    @wraps(function)
    async def wrapped(*args, **kwargs):
        db = call.bind(*args, **kwargs).arguments["db"]
        outer = not db.info.get("service_transaction_depth", 0)
        async with UnitOfWork(db).transaction():
            result = await function(*args, **kwargs)
        if outer:
            get_logger(channel or "common").info("业务操作成功：{}", function.__name__)
        return result

    return wrapped
