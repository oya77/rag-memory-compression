"""手动压缩的报告与用量记录。"""

from sqlalchemy import JSON, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database.base import BaseRecord


class CompressionRun(BaseRecord):
    __tablename__ = "compression_runs"
    __table_args__ = (Index("ix_compression_runs_conversation_id_id", "conversation_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"))
    method: Mapped[str] = mapped_column(String(16))
    params: Mapped[dict] = mapped_column(JSON)
    trace: Mapped[dict] = mapped_column(JSON)
    tokens: Mapped[dict] = mapped_column(JSON)
