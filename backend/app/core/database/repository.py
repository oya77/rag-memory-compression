"""通用读写：默认只看未删除记录，只 flush，不提交。"""

from typing import Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

Record = TypeVar("Record")


class RecordRepository(Generic[Record]):
    """单个模型的通用读写。"""

    def __init__(self, db: AsyncSession, model: type[Record]):
        self.db = db
        self.model = model

    def query(self, *conditions, include_deleted: bool = False):
        """拼查询。平时排除已删除记录。"""
        statement = select(self.model).where(*conditions)
        if not include_deleted:
            statement = statement.where(self.model.is_deleted.is_(False))
        return statement

    async def get(self, key: int, *, include_deleted: bool = False) -> Record | None:
        """按主键取一行。"""
        return await self.db.scalar(
            self.query(self.model.id == key, include_deleted=include_deleted)
        )

    async def count(self, *conditions, include_deleted: bool = False) -> int:
        """按条件计数。"""
        statement = self.query(*conditions, include_deleted=include_deleted)
        total = await self.db.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        return int(total or 0)

    async def add(self, row: Record) -> Record:
        """放入当前会话并 flush，不提交。"""
        self.db.add(row)
        await self.db.flush()
        await self.db.refresh(row)
        return row

    async def mark_deleted(self, row: Record) -> Record:
        """打删除标记并 flush，不提交。"""
        row.is_deleted = True
        await self.db.flush()
        return row
