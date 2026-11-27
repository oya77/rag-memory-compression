"""创建时间、更新时间与软删除标记。已删除为真，未删除为假。"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import Boolean, DateTime, text
from sqlalchemy.orm import Mapped, mapped_column

beijing = timezone(timedelta(hours=8))


class TimestampMixin:
    """created_at、updated_at，默认取东八区当前时间。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(beijing),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(beijing),
        onupdate=lambda: datetime.now(beijing),
    )


class SoftDeleteMixin:
    """软删标记：False 未删除，True 已删除。"""

    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("0"),
        nullable=False,
    )
