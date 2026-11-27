"""写入模型基类。业务表继承 BaseRecord，自带时间和软删标记。"""

from sqlalchemy.orm import DeclarativeBase

from app.core.database.mixins import SoftDeleteMixin, TimestampMixin


class BaseRecord(SoftDeleteMixin, TimestampMixin, DeclarativeBase):
    """业务表公共基类。"""
